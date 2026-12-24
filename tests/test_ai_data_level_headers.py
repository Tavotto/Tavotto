"""组名下面还有一行数字水平（时间点、剂量）的表，和行首写着「第几次重复」的表（ADR 0178 修订 2026-12-25 二）。
那一行数字不许当成一次观测画进图里；每行只是一次重复时，不拿第一组的数值当横轴。"""

from __future__ import annotations

import pytest

from tavotto.engine import (
    ai_data_conventions as C,
    ai_data_figure as adf,
    ai_data_propose as P,
)
from test_ai_data_profile import make_xlsx

ROWS = [
    [4.8, 14.4, 15.1, 0.2, 1.9, -3.0],
    [1.4, 3.5, 19.5, 2.3, -0.8, -3.1],
    [1.0, 9.4, 0.3, 0.1, -2.4, -3.5],
    [3.9, 7.7, 12.6, -1.2, 0.6, -0.4],
    [2.2, 11.9, 17.0, 1.1, -1.5, 2.8],
]
HEADS = ["KPWT (hpi)", "", "", "PBS (hpi)", "", ""]
LEVELS = [24, 48, 72, 24, 48, 72]


def _read(tmp_path, rows):
    return adf.inspect_data_source(make_xlsx(tmp_path / "t.xlsx", {"S": rows}), v2=True)


def _top(tmp_path, rows):
    make_xlsx(tmp_path / "t.xlsx", {"S": rows})
    got = P.propose(
        tmp_path, project="p", folder="", table="t.xlsx", render="lazy", understand=False
    )
    return got["items"][0]


def test_the_row_of_levels_is_part_of_the_header(tmp_path):
    s = _read(tmp_path, [HEADS, LEVELS, *ROWS])
    assert s.columns == [
        *[f"KPWT (hpi) · {n}" for n in (24, 48, 72)],
        *[f"PBS (hpi) · {n}" for n in (24, 48, 72)],
    ]
    assert len(s.rows) == len(ROWS) and s.rows[0][0] == "4.8"


def test_each_column_is_then_compared_as_a_group(tmp_path):
    top = _top(tmp_path, [HEADS, LEVELS, *ROWS])
    assert top["title_code"] in ("points_mean", "box_points", "violin_points")
    assert len(top["values"]["y"]) == 6 and not top["values"].get("x")


@pytest.mark.parametrize(
    ("above", "row", "below"),
    [
        (HEADS, [24, 48, 72, 24, 48, 96], ROWS[0]),  # 两组的数不一样：可能就是数据
        (HEADS, [24, 72, 48, 24, 72, 48], ROWS[0]),  # 不是从小到大
        (["Dose", "", ""], [1.5, 2.5, 4.0], [3, 1, 2]),  # 只有一个组名：无从对照
        (HEADS, LEVELS, LEVELS),  # 下一行也一样：这种写法是数据
        (["ID", "A", "", "B", ""], [7, 24, 48, 24, 48], [8, 3, 1, 2, 5]),  # 编号列在这一行也有数
    ],
)
def test_a_row_that_may_be_data_stays_data(above, row, below):
    assert not adf._level_row(*[[str(c) for c in r] for r in (above, row, below)])


def test_replicate_labels_mean_the_rows_are_only_samples(tmp_path):
    rows = [
        ["", "Cre-", "Tet tcKO"],
        ["Replicate 1", 21, 30.7],
        ["Replicate 2", 21.3, 41.7],
        ["Replicate 3", 14.7, 32.3],
    ]
    top = _top(tmp_path, rows)
    assert top["title_code"] == "points_mean" and top["values"]["y"] == ["Cre-", "Tet tcKO"]


@pytest.mark.parametrize(
    ("cells", "want"),
    [
        (["Replicate 1", "Replicate 2"], True),
        (["Bio rep 1", "Bio rep 2", "Bio rep 3"], True),
        (["重复1", "重复2"], True),
        (["n = 1", "n = 2"], True),
        (["Sample 1", "Sample 2"], False),  # 可能正是要比较的样品
        (["Day 1", "Day 2"], False),
        (["Replicate 2", "Replicate 1"], False),
        (["Reporter 1", "Reporter 2"], False),
    ],
)
def test_which_row_labels_only_number_the_replicates(cells, want):
    assert C.nth_rows(cells) is want


def test_replicate_numbers_are_still_not_levels():
    cols = [f"{g} · {k}" for g in ("Sham", "TAC") for k in (1, 2, 3)]
    assert C.two_factors(cols) is None and not C.level_grid(cols)
    assert C.level_grid([f"{g} · {k}" for g in ("Sham", "TAC") for k in (0, 10, 50)])
