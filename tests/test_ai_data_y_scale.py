# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""纵轴刻度（#3010，ADR 0215 修订 2026-12-16）：用户在分析需求里要「纵轴用对数坐标」，模型经 `finish(plot.y_scale="log")` 建议，
推荐的趋势图才真画对数纵轴；画出来的纵轴含 0 / 负数时整张保持线性并如实报 `y_scale_note`。判据的主语：**推荐那张图的配方刻度**与响应里的 `roles`。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_propose as P
from tests.test_ai_data_log_x import TREND, out_of, scales, table
from tests.test_ai_data_propose import project  # noqa: F401

LINEAR_X = tuple(range(0, 60, 10))


def growth(ys):
    return "time_h,control\n" + "".join(f"{i},{y}\n" for i, y in enumerate(ys))


GROWTH = growth((1.0, 2.1, 4.3, 8.0, 16.5, 31.0))


def test_log_request_draws_a_log_y_axis(project):
    out = out_of(project, GROWTH, y_scale="log")
    assert out["items"][0]["title_code"] in TREND
    assert {s for c, s in scales(out).items() if c in TREND} == {"log_y"}
    assert out["roles"]["y_scale"] == "log" and "y_scale_note" not in out["roles"]


def test_nothing_is_log_without_a_request(project):
    out = out_of(project, GROWTH)
    assert set(scales(out).values()) == {"linear"} and "y_scale" not in out["roles"]


def test_log_x_and_log_y_combine(project):
    out = out_of(project, table((0.001, 0.01, 0.1, 1, 10, 100)), y_scale="log")
    assert {s for c, s in scales(out).items() if c in TREND} == {"log_xy"}


@pytest.mark.parametrize(
    "ys", [(0, 2.1, 4.3, 8.0, 16.5, 31.0), (-1, 2, 3, 4, 5, 6)], ids=["zero", "negative"]
)
def test_nonpositive_values_fall_back_to_linear_and_say_so(project, ys):
    out = out_of(project, growth(ys), y_scale="log")
    assert set(scales(out).values()) == {"linear"}
    assert out["roles"]["y_scale"] == "linear" and out["roles"]["y_scale_note"] == "nonpositive"
    assert out["items"][0]["unplotted"]["count"] == 0  # 一个点不丢


def test_the_user_can_go_back_to_linear_and_closed_set(project):
    out = out_of(project, GROWTH, y_scale="linear")
    assert set(scales(out).values()) == {"linear"} and out["roles"]["y_scale"] == "linear"
    assert "y_scale" not in out_of(project, GROWTH, y_scale="ln")["roles"]


def test_a_text_column_with_numbers_only_counts_what_is_drawn(project):
    """没有测量值的格子不挡对数：只看真会画的点。"""
    out = out_of(project, "time_h,control\n0,1\n1,2\n2,\n3,8\n4,16\n", y_scale="log")
    assert out["roles"]["y_scale"] == "log"


def test_suggestion_conversion_and_user_wins(tmp_path):
    path = tmp_path / "t.csv"
    path.write_text(GROWTH, encoding="utf-8")
    vals = adf.inspect_data_source(path, None, v2=True)
    got = P.suggested_answers(vals, {"y": ["control"], "x": "time_h", "y_scale": "log"})
    assert got == {"y": "control", "x": "time_h", "y_scale": "log"}
    assert "y_scale" not in P.suggested_answers(vals, {"y": ["control"], "y_scale": "linear"})
    assert P.suggested_answers(vals, {"y": ["ghost"], "y_scale": "log"}) == {}
    assert P.merge_suggested({}, got)["y_scale"] == "log"
    assert "y_scale" not in P.merge_suggested(
        {"y_scale": "linear"}, got
    )  # 用户点过「改用线性刻度」：以用户的为准


def test_prepared_table_suggestion_reaches_the_recommended_chart(project):
    """端到端的一半：整理好的表 + 模型建议 `y_scale=log` → 推荐图是对数纵轴（与 `answers.y_scale` 同一条路）。"""
    out = out_of(project, GROWTH, **P.merge_suggested({}, {"y": "control", "y_scale": "log"}))
    assert scales(out)[out["items"][0]["title_code"]] == "log_y"
