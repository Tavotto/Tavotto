"""等距网格 + 列名加分选横轴、横轴依据码 `x_basis`、宽表多于 3 列的默认、宽表带文字备注列（ADR 0178「修订（2026-12-09）：宽表与横轴」F3–F5）。

判据的主语：

* 网格事实量的是**一列数值按行序的取值**（`adf.grid_values`）：严格单调、相邻差值恒定。等距的测量值同样满足——所以它是证据，不是结论。
* 横轴加分量的是 `default_candidates` 返回的 `roles.x`：只在规则原本按位置猜的地方生效（没点名、没有分组列、候选里没有日期）；
  「唯一一列等距」或「等距且名字在闭集里」才加分，两列以上等距而没有名字佐证 = 判不了，保持原行为（问用户）。
* `x_basis` 是后端记下的「这根横轴凭什么定下」：点名一律 `picked_user`（界面再按自己记的 AI 套用改成 `picked_ai`）。
"""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as R

NONE = R.Confirmed()


def _write(tmp_path: Path, header: list[str], rows: list[list], name: str = "t.csv") -> Path:
    p = tmp_path / name
    p.write_text(
        "\n".join([",".join(header), *(",".join(map(str, r)) for r in rows)]) + "\n",
        encoding="utf-8",
    )
    return p


def _resolve(tmp_path: Path, header, rows, picks=None, hint=None, sample=True):
    """规则此刻的列角色。默认在最前面加一列文字的 `sample`（每行不同）：第一列是文字时不是「宽表约定」，横轴要由取值结构 / 等距网格来定；
    纵轴的问题答「不确定」（与懒模式同一口径）。"""
    if sample:
        header = ["sample", *header]
        rows = [[f"S{i}", *r] for i, r in enumerate(rows)]
    picks = {"y": "unsure", **(picks or {})}
    p = _write(tmp_path, header, rows)
    prof = adf.profile_folder(tmp_path)
    vals = adf.inspect_data_source(p, None, v2=True)
    (entry,) = prof.tables
    return vals, R.resolve_roles(entry, hint, dict(picks or {}))


def _defaults(tmp_path: Path, header, rows, picks=None):
    """像懒模式那样：问题一律答「不确定」直到出备选。"""
    p = _write(tmp_path, header, rows)
    prof = adf.profile_folder(tmp_path)
    vals = adf.inspect_data_source(p, None, v2=True)
    picks = dict(picks or {})
    for _ in range(6):
        res = R.default_candidates(prof, table=p.name, confirmed=NONE, values=vals, picks=picks)
        if isinstance(res, R.NeedsChoice):
            picks.update(res.unsure.answer)
            continue
        return vals, res
    raise AssertionError("问题没完没了")


def _rand(n: int, seed: int) -> list[float]:
    rng = random.Random(seed)
    return [round(rng.uniform(1, 99), 2) for _ in range(n)]


# --------------------------------------------------------------------------- 网格事实
def test_grid_values_accepts_equal_steps_up_and_down_and_float_steps():
    assert adf.grid_values([0, 2, 4, 6, 8])
    assert adf.grid_values([8, 6, 4, 2, 0])
    assert adf.grid_values([0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7])  # 小数步长的舍入误差不算
    assert adf.grid_values([1e6, 1e6 + 5, 1e6 + 10, 1e6 + 15])


@pytest.mark.parametrize(
    "values",
    [
        [0, 1, 2],  # 够长（刚好 GRID_MIN_ROWS）——下面单独正例；这里放太短的
    ][:0]
    + [
        [0, 1],  # 太短
        [1, 1, 1, 1],  # 常数
        [0, 1, 2, 4, 5],  # 步长变了
        [0, 2, 1, 3, 4],  # 不单调
        [0, 1, 2, 3, 2],  # 回头
        [1, 2, 4, 8, 16],  # 等比不是等距
    ],
)
def test_grid_values_rejects_everything_else(values):
    assert not adf.grid_values(values)


def test_grid_boundary_is_three_rows():
    assert adf.GRID_MIN_ROWS == 3 and adf.grid_values([5, 10, 15]) and not adf.grid_values([5, 10])


def test_an_evenly_spaced_measurement_is_a_grid_too_which_is_why_it_is_only_evidence():
    assert adf.grid_values([10.0, 20.0, 30.0, 40.0, 50.0, 60.0])  # 按固定步长排好的读数


def test_summary_records_grid_for_clean_numeric_columns_only(tmp_path):
    rows = [[i * 0.5, f"S{i}", _rand(9, 3)[i], i] for i in range(9)]
    p = _write(tmp_path, ["pos", "name", "reading", "n"], rows)
    s = adf.inspect_data_source(p, None, v2=True)
    assert s.grid == ["pos", "n"] or s.grid == ["pos"]  # `n` 若被判成行号则不在
    assert "reading" not in s.grid and "name" not in s.grid
    assert "grid" not in s.to_dict()  # 只是事实，不进对外响应


def test_large_tables_have_no_grid(tmp_path):
    p = _write(tmp_path, ["t", "y"], [[i, i * i % 7] for i in range(30)])
    assert adf.inspect_data_source(p, None).grid == []  # v1（无行数据）保持现有行为


# --------------------------------------------------------------------------- 列名闭集
@pytest.mark.parametrize(
    "name",
    ["time", "Time", "time_h", "conc_uM", "Concentration", "temp (C)", "t", "x", "wavenumber"],
)
def test_grid_names_accept_the_closed_set_with_optional_unit_suffix(name):
    assert R.grid_named(name)


@pytest.mark.parametrize("name", ["weight", "timeline", "signal", "time_series_of_everything", ""])
def test_grid_names_reject_everything_else(name):
    assert not R.grid_named(name)


# --------------------------------------------------------------------------- 横轴加分
def _reading_pos_signal(n: int = 9):
    return [[_rand(n, 1)[i], i * 0.5, _rand(n, 2)[i]] for i in range(n)]


def test_a_single_grid_column_is_the_x_when_the_rule_used_to_ask(tmp_path):
    """旧：两个候选横轴、没有 `design` 线索 → 问 `pick_x`；新：恰好一列等距 → 它是横轴（`x_basis == grid`）。"""
    _, res = _resolve(tmp_path, ["reading", "pos", "signal"], _reading_pos_signal())
    assert isinstance(res, R._Roles)
    assert res.x_ord == "pos" and res.x_basis == "grid" and res.ys == ("signal",)


def test_a_named_grid_column_beats_an_unnamed_one(tmp_path):
    """两列都等距：名字在闭集里的那一列（`time`）是横轴，`x_basis == grid_named`。"""
    rows = [[i * 3, i * 0.5, _rand(9, 2)[i]] for i in range(9)]
    _, res = _resolve(tmp_path, ["alpha", "time", "signal"], rows)
    assert isinstance(res, R._Roles) and res.x_ord == "time" and res.x_basis == "grid_named"


def test_two_unnamed_grid_columns_are_undecidable_and_still_ask(tmp_path):
    """判不了（反例：等距的测量值）：两列都等距、名字都不在闭集里 → 不加分，保持原行为（问 `pick_x`）。"""
    rows = [[i * 3, i * 0.5 + 10, _rand(9, 2)[i]] for i in range(9)]
    _, res = _resolve(tmp_path, ["alpha", "beta", "signal"], rows)
    assert isinstance(res, R.NeedsChoice) and res.question_code == "pick_x"


def test_a_grid_measurement_does_not_beat_a_time_named_column_that_is_not_a_grid(tmp_path):
    """线索打架：`time_s` 有重复取值（不是网格），另一列 `other_mV` 恰好等距——等距的测量值，不加分，仍问 `pick_x`。"""
    rows = [[(i // 2) * 0.01, _rand(12, 2)[i], i * 0.001] for i in range(12)]
    _, res = _resolve(tmp_path, ["time_s", "signal_mV", "other_mV"], rows)
    assert isinstance(res, R.NeedsChoice) and res.question_code == "pick_x"


def test_a_name_alone_is_never_enough(tmp_path):
    """名字在闭集里、取值却不是等距（随机的 `time`）→ 不加分。"""
    rows = [[_rand(9, 1)[i], _rand(9, 5)[i], _rand(9, 2)[i]] for i in range(9)]
    _, res = _resolve(tmp_path, ["time", "reading", "signal"], rows)
    assert isinstance(res, R.NeedsChoice) and res.question_code == "pick_x"


def test_a_pick_or_a_named_column_in_the_hint_always_wins_over_the_grid(tmp_path):
    rows = _reading_pos_signal()
    _, res = _resolve(tmp_path, ["reading", "pos", "signal"], rows, picks={"x": "reading"})
    assert res.x_ord == "reading" and res.x_basis == "picked_user"
    _, res = _resolve(tmp_path, ["reading", "pos", "signal"], rows, hint="plot signal vs reading")
    assert res.x_ord == "reading" and res.x_basis == "picked_user"


def test_a_group_column_keeps_the_comparison_as_the_main_figure(tmp_path):
    """有分组列时不拿等距网格去换横轴（分组比较是主图）：与从前逐字相同。"""
    rows = [[i * 0.5, "ab"[i % 2], _rand(9, 2)[i], _rand(9, 3)[i]] for i in range(9)]
    _, res = _resolve(tmp_path, ["pos", "arm", "reading", "signal"], rows)
    assert isinstance(res, R._Roles) and res.cats == ("arm",)
    assert res.x_basis != "grid"


def test_a_date_column_is_ahead_of_the_grid(tmp_path):
    rows = [[f"2026-01-{i + 1:02d}", i * 0.5, _rand(9, 2)[i], _rand(9, 3)[i]] for i in range(9)]
    _, res = _resolve(tmp_path, ["day_of", "pos", "reading", "signal"], rows)
    assert isinstance(res, R._Roles) and res.x_ord == "day_of" and res.x_basis == "date"


# --------------------------------------------------------------------------- x_basis 其余码
def test_x_basis_design_block_and_levels(tmp_path):
    h = ["subject", "reading", "time", "score"]
    rows = [
        [s, r, t, v]
        for s in range(1, 7)
        for r, t, v in zip(_rand(6, s), (0, 1, 2, 4, 8, 12), _rand(6, 9 + s))
    ]
    _, res = _resolve(tmp_path, h, rows, sample=False)
    assert isinstance(res, R._Roles) and res.x_ord == "time" and res.x_basis == "design_block"
    rng = random.Random(4)
    rows = [[d, round(rng.uniform(1, 9), 2)] for d in (0.5, 1.0, 2.0) for _ in range(8)]
    _, res = _resolve(tmp_path, ["dose", "len"], rows, sample=False)
    assert isinstance(res, R._Roles) and res.x_ord == "dose" and res.x_basis == "design_levels"


def test_x_basis_wide_first_when_the_first_column_is_not_a_grid(tmp_path):
    rows = [[t, 1 + 0.1 * t, 2 + 0.2 * t] for t in (0, 1, 2, 4, 8, 16, 32)]
    vals, res = _resolve(tmp_path, ["time_h", "ctrl", "drug"], rows, sample=False)
    assert vals.layout == "wide" and "time_h" not in vals.grid
    assert isinstance(res, R._Roles) and res.x_ord == "time_h" and res.x_basis == "wide_first"


def test_x_basis_is_in_the_known_code_set():
    assert set(R.X_BASIS) == {
        "wide_first",
        "grid",
        "grid_named",
        "design_block",
        "design_levels",
        "date",
        "picked_user",
        "picked_ai",
    }


# --------------------------------------------------------------------------- F4：宽表多于 3 列
def _wide(n_series: int, n: int = 13):
    header = ["time_h"] + [f"s{i}" for i in range(1, n_series + 1)]
    rows = [
        [t] + [round(1 + 0.1 * (i + 1) * t + (i * 7 % 3) * 0.01, 3) for i in range(n_series)]
        for t in range(n)
    ]
    return header, rows


def test_a_wide_table_with_more_than_three_series_draws_the_first_three_by_default(tmp_path):
    h, rows = _wide(5)
    vals, res = _defaults(tmp_path, h, rows)
    assert res.roles["x"] == "time_h" and res.roles["y"] == ["s1", "s2", "s3"]
    assert res.roles["x_basis"] == "grid_named"
    assert res.roles["options"]["y"] == [
        "time_h",
        "s1",
        "s2",
        "s3",
        "s4",
        "s5",
    ]  # 其余列仍可在「纵轴」里加
    assert res.items[0].code == "line_points" and res.items[0].recipe.y == ("s1", "s2", "s3")


def test_the_user_can_extend_the_default_up_to_the_multi_y_limit(tmp_path):
    h, rows = _wide(9)
    picks = {"y": [f"s{i}" for i in range(1, R.MULTI_Y_MAX + 1)]}
    assert len(picks["y"]) == R.MULTI_Y_MAX == 8
    _, res = _defaults(tmp_path, h, rows, picks)
    assert res.roles["y"] == picks["y"] and res.roles["x"] == "time_h"
    assert res.items[0].recipe.y == tuple(picks["y"])


def test_three_series_or_fewer_are_unchanged(tmp_path):
    h, rows = _wide(3)
    _, res = _defaults(tmp_path, h, rows)
    assert res.roles["y"] == ["s1", "s2", "s3"]


# --------------------------------------------------------------------------- F5：宽表带文字备注列
def test_a_wide_table_with_a_note_column_is_still_wide(tmp_path):
    h = ["time_h", "ctrl", "drugA", "note"]
    rows = [[t, 1 + 0.1 * t, 1 + 0.2 * t, f"run {t} ok"] for t in range(13)]
    vals, res = _defaults(tmp_path, h, rows)
    assert vals.layout == "wide"
    assert res.roles["x"] == "time_h" and res.roles["y"] == ["ctrl", "drugA"]
    assert res.items[0].code == "line_points"


def test_a_note_column_with_repeated_values_is_a_group_and_the_table_is_not_wide(tmp_path):
    h = ["time_h", "ctrl", "drugA", "arm"]
    rows = [[t, 1 + 0.1 * t, 1 + 0.2 * t, "ab"[t % 2]] for t in range(12)]
    vals = adf.inspect_data_source(_write(tmp_path, h, rows), None, v2=True)
    assert vals.layout != "wide" and "arm" in vals.groups
