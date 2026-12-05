"""数据出图：点名的横轴是文字列、而纵轴点名了表里**全部**数值列时，文字横轴不能被悄悄丢掉（ADR 0178 修订 2026-12-04 的补漏）。

漏洞：`_resolve_roles` 先走 `_stack_roles`（「列当分组」：几列各自的分布，只有点名才进），它在 `x_text_pick` 之前返回，
文字横轴于是被丢掉，推荐退成「几列各自的分布」且 `x` 为空。修法只收紧：`picks.x` 是文字列时 `_stack_roles` 不进，交给 `_resolve_roles_raw`
照 #2571 的规则处理（当类别横轴画，或如实说 `x_not_categorical`）。

判据的主语：量的是 `propose` 响应（`kind` / `reasons` / 备选的 `values.x`、`values.stack`），不是「没报错」。
错图 = 点名了文字横轴却出现 `stack` 非空（几列各自的分布）而 `x` 为空的备选。数据全是手写合成表。
反证：去掉 `_stack_roles` 里新加的那一行，下面「不再丢横轴」几条变红（`test_counter_proof_*`）。
"""

from __future__ import annotations

import csv
import socket
from pathlib import Path

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_propose as P, ai_data_recipe as R
from tavotto.engine.agent_runner import wires


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network touched")

    monkeypatch.setattr(wires, "post_json", boom)
    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(socket, "getaddrinfo", boom)
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    monkeypatch.setattr(P, "CANDIDATE_ROOT", tmp_path / "propose")


def _table(tmp_path: Path, name: str, header: list[str], rows: list[list]) -> Path:
    f = tmp_path / ("proj_" + name) / "g"
    f.mkdir(parents=True)
    with open(f / "t.csv", "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows([header, *rows])
    return f


def _unique_labels(tmp_path: Path, n: int) -> Path:
    """每行一个名字 + 3 个数值列（同一种量，列名没有单位后缀）。"""
    rows = [[f"k{i:02d}", 3 + i * 0.1, 3.2 + i * 0.11, 2.9 + i * 0.09] for i in range(n)]
    return _table(tmp_path, f"u{n}", ["pair", "a", "b", "c"], rows)


def _repeated_labels(tmp_path: Path) -> Path:
    """4 个水平、每个重复 3 行的文字列（`groups` 里，能当类别横轴）+ 3 个数值列。"""
    rows = [[f"g{i % 4}", 3 + i * 0.1, 3.2 + i * 0.11, 2.9 + i * 0.09] for i in range(12)]
    return _table(tmp_path, "rep", ["cond", "a", "b", "c"], rows)


def _run(f: Path, answers: dict) -> dict:
    return P.propose(
        f.parent, project="p", folder="g", render="lazy", understand=False, answers=answers
    )


def _shapes(out: dict) -> list[tuple[str, object, tuple]]:
    return [
        (i["title_code"], i["values"].get("x"), tuple(i["values"].get("stack") or ()))
        for i in out.get("items", [])
    ]


ALL_Y = ["a", "b", "c"]


def test_71_unique_labels_and_all_columns_as_y_says_why_it_cannot_draw(tmp_path):
    """每行一个名字、71 个（> 30，竖向排序图放不下）+ 全部数值列当 y + 点名文字横轴：不再退成「几列各自的分布」。
    这张表的名字 `k00`…`k70` 是逐行加 1 的编号，横向排序点图（ADR 0178 修订 2026-12-05）不画编号：如实说是编号（`x_serial_like`，从前笼统的 `x_not_categorical`）。"""
    f = _unique_labels(tmp_path, 71)
    out = _run(f, {"x": "pair", "y": ALL_Y})
    assert out["kind"] == "nothing" and out["reasons"] == ["x_serial_like"], out.get("reasons")
    assert not out.get("items")
    assert out["roles"]["x"] == "pair"  # 右栏横轴一栏显示用户点的那一列、下拉照常给


def test_71_scrambled_labels_and_all_columns_as_y_draw_the_last_column_only_and_say_so(tmp_path):
    """名字不是编号（行序被打乱）：与 12 个名字同一条规则——多列纵轴没有有序横轴时只画最后一个数值列，响应如实报；> 30 个名字走横向排序点图、只画数值最高的 20 个。"""
    rows = [
        [f"k{(i * 7) % 71:02d}", 3 + i * 0.1, 3.2 + i * 0.11, 2.9 + i * 0.09] for i in range(71)
    ]
    f = _table(tmp_path, "scr", ["pair", "a", "b", "c"], rows)
    out = _run(f, {"x": "pair", "y": ALL_Y})
    assert out["kind"] == "candidates", out.get("reasons")
    assert _shapes(out)[0][:2] == ("ranking_dots", "pair")
    assert out["roles"]["y"] == ["c"]


def test_71_scrambled_labels_and_all_columns_as_y_draw_the_last_column_only_and_say_so(tmp_path):
    """名字不是编号（行序被打乱）：与 12 个名字同一条规则——多列纵轴没有有序横轴时只画最后一个数值列，响应如实报；> 30 个名字走横向排序点图、只画数值最高的 20 个。"""
    rows = [
        [f"k{(i * 7) % 71:02d}", 3 + i * 0.1, 3.2 + i * 0.11, 2.9 + i * 0.09] for i in range(71)
    ]
    f = _table(tmp_path, "scr", ["pair", "a", "b", "c"], rows)
    out = _run(f, {"x": "pair", "y": ALL_Y})
    assert out["kind"] == "candidates", out.get("reasons")
    assert _shapes(out)[0][:2] == ("ranking_dots", "pair")
    assert out["roles"]["y"] == ["c"]


def test_12_unique_labels_and_all_columns_as_y_keeps_the_text_x(tmp_path):
    """12 个名字（≤ 30）：名字不是分组，但是排序图的类别轴——文字横轴留着。多列纵轴没有有序横轴时本来就当没给（`_resolve_roles` 既有规则：
    分布 / 比较类只画一列），回到规则结果 = 最后一个数值列的排序点图 / 柱图，横轴是点名的 `pair`。关键：没有 `stack`、x 不为空。"""
    f = _unique_labels(tmp_path, 12)
    out = _run(f, {"x": "pair", "y": ALL_Y})
    assert out["kind"] == "candidates"
    shapes = _shapes(out)
    assert shapes[0][0] == "ranking_points" and shapes[0][1] == "pair", shapes
    assert not any(stack for _c, _x, stack in shapes), shapes
    assert out["roles"]["y"] == ["c"]  # 响应如实报「只画了哪一列」


def test_text_x_in_groups_keeps_the_category_axis_with_all_columns_as_y(tmp_path):
    """文字列在 `groups` 里（4 个水平、有重复）：这条路本来就不进 `_stack_roles`（有文字分组列），改前改后相同——对照，保证没有 `stack`、横轴 / 分组仍是 cond。"""
    f = _repeated_labels(tmp_path)
    out = _run(f, {"x": "cond", "y": ALL_Y})
    assert out["kind"] == "candidates"
    shapes = _shapes(out)
    assert shapes and not any(stack for _c, _x, stack in shapes), shapes
    assert all(
        i["values"].get("x") == "cond" or i["values"].get("group") == "cond" for i in out["items"]
    )


@pytest.mark.parametrize("answers", [{"y": ALL_Y}, {"y": ALL_Y, "x": "none"}])
def test_without_a_text_x_the_stack_path_is_unchanged(tmp_path, answers):
    """对照：没点横轴（或点 none）——真的是「几列各自的分布」，仍走 `_stack_roles`（x 为空、`stack` = 三列）。"""
    out = _run(_unique_labels(tmp_path, 12), answers)
    assert out["kind"] == "candidates"
    shapes = _shapes(out)
    assert shapes and all(x is None and stack == tuple(ALL_Y) for _c, x, stack in shapes), shapes


def test_a_numeric_x_pick_does_not_trip_the_gate(tmp_path):
    """对照：点名的横轴不是文字列（数值列）时闸门不动，`_stack_roles` 的既有判断照旧（有有序横轴存在 → 不进）。"""
    f = _unique_labels(tmp_path, 12)
    values = adf.inspect_data_source(f / "t.csv", None, v2=True)
    assert R.x_text_pick(values, "a") is None

    class _E:
        summary = values
        merge = None

    assert (
        R._stack_roles(_E(), None, {"y": ["a", "b"], "x": "c"}) is None
    )  # 有序横轴 c 点名了：既有规则
    assert R._stack_roles(_E(), None, {"y": ALL_Y, "x": "pair"}) is None  # 文字横轴：新闸门
    assert R._stack_roles(_E(), None, {"y": ALL_Y}) is not None  # 没点：仍进


def test_x_text_pick_is_exactly_text_columns(tmp_path):
    f = _unique_labels(tmp_path, 12)
    values = adf.inspect_data_source(f / "t.csv", None, v2=True)
    assert R.x_text_pick(values, "pair") == "pair"
    for pick in ("none", "unsure", "missing", None, "a"):
        assert R.x_text_pick(values, pick) is None


@pytest.mark.parametrize("n", [12, 71])
def test_counter_proof_gate_line_is_what_drops_x(tmp_path, monkeypatch, n):
    """反证：把闸门打成「永远不是文字列」（回到改前），点名了文字横轴的表又出「x 为空的几列分布」（`stack` 三列）。"""
    f = _unique_labels(tmp_path, n)
    monkeypatch.setattr(R, "x_text_pick", lambda s, pick: None)
    out = _run(f, {"x": "pair", "y": ALL_Y})
    shapes = _shapes(out)
    assert out["kind"] == "candidates" and shapes
    assert all(x is None and stack == tuple(ALL_Y) for _c, x, stack in shapes), shapes
