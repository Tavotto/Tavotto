"""数据出图：模型建议的横轴是文字列时，`x_kind` 不生效、该列只当类别横轴（ADR 0178 修订 2026-12-04；ADR 0215 的建议画法换算）。

判据的主语：

* **量的对象**：`suggested_answers` 换出来的默认回答（文字横轴原样留着、不再被悄悄换成分组），以及 `propose` 最后给出的**备选的横轴 / 分组列**与响应的 `kind` /
  `reasons` ——不是只看「没报错」。「错图」的判法是：推荐图的横轴是一个**数值编号列**、而且画的是趋势类（折线），那是没人要求的图。
* **边界（每种情形的结果）**：文字列在 `groups` 里（≤ 12 个水平、不像编号）→ 比较类图，该列做类别横轴、点名的分组列做颜色分组；文字列取值太多 / 像编号 →
  `nothing` + `x_not_categorical`（右栏的下拉仍给）；数值 / 日期横轴 + `measure`（对照）一个字不变。
* 数据全是人工合成的小表（列名中性），不含任何真实文件的内容。
* 反证：把 `x_text_pick` 打成「永远不是文字列」（回到改前：文字横轴被丢掉、规则另挑数值列当横轴），「不再出现编号列折线」那条变红（`test_counter_proof_*`）。
"""

from __future__ import annotations

import csv
import socket
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_propose as P, ai_data_recipe as R
from tavotto.engine.agent_runner import prepare_tools, wires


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


def _param_table(tmp_path: Path) -> Path:
    """合成的参数长表：`kind`（4 个水平）、`pair`（16 个水平，每个 ≥ 2 行）、`param`（24 个水平，每个 6 行）、数值列 `slot`（0–13 的整数，随行变）、`value`。"""
    rows = []
    for pi in range(24):
        for j in range(6):
            rows.append(
                [
                    ["atom", "bond", "angle", "torsion"][pi % 4],
                    f"pair_{(pi * 7 + j) % 16:02d}",
                    f"param_{pi:02d}",
                    (pi * 3 + j * 2) % 14,
                    round(5 + pi * 4.1 + j * 1.3, 3),
                ]
            )
    f = tmp_path / "proj" / "g"
    f.mkdir(parents=True)
    with open(f / "t.csv", "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows([["kind", "pair", "param", "slot", "value"], *rows])
    return f


def _plot(tmp_path: Path, plot: dict) -> tuple[dict, dict]:
    """模型的建议 → 默认回答 → `propose`（与产品里 `prepared` 那条路同一组函数）。返回 `(回答, 响应)`。"""
    f = _param_table(tmp_path)
    values = adf.inspect_data_source(f / "t.csv", None, v2=True)
    ans = P.merge_suggested({}, P.suggested_answers(values, plot))
    out = P.propose(f.parent, project="p", folder="g", render="lazy", understand=False, answers=ans)
    return ans, out


def _shapes(out: dict) -> list[tuple[str, object, object]]:
    return [(i["title_code"], i["values"].get("x"), i["values"].get("group")) for i in out["items"]]


TREND_CODES = {"line_points", "line_band", "line_units"}


def test_a_text_x_stays_the_x_and_x_kind_does_not_apply(tmp_path):
    f = _param_table(tmp_path)
    values = adf.inspect_data_source(f / "t.csv", None, v2=True)
    assert "kind" in values.groups
    got = P.suggested_answers(
        values, {"y": ["value"], "x": "kind", "x_kind": "measure", "group": "param"}
    )
    # 文字横轴原样留着；不再换成分组（那会让另给的分组列顶替成横轴），`x_kind` 不生效（没有 `x_measure`）
    assert got == {"y": "value", "x": "kind", "group": "param"}
    # 对照：单独给一个文字横轴、没有分组
    assert P.suggested_answers(values, {"y": ["value"], "x": "kind", "x_kind": "measure"}) == {
        "y": "value",
        "x": "kind",
    }
    # 文字横轴与分组是同一列：分组丢，横轴留
    assert P.merge_suggested({}, {"y": "value", "x": "kind", "group": "kind"}) == {
        "y": "value",
        "x": "kind",
    }


def test_text_x_with_a_group_draws_comparison_with_that_x_and_that_group(tmp_path):
    ans, out = _plot(tmp_path, {"y": ["value"], "x": "kind", "x_kind": "measure", "group": "param"})
    assert ans == {"y": "value", "x": "kind", "group": "param"}
    assert out["kind"] == "candidates"
    shapes = _shapes(out)
    assert shapes[0] == (
        "points_mean",
        "kind",
        "param",
    )  # 横轴是点名的文字列、颜色分组是点名的另一列
    assert not any(code in TREND_CODES or code.startswith("scatter") for code, _x, _g in shapes)
    # 点名的分组水平很多：仍按 #2547 的子集画，说明照旧在
    assert out["group_levels"]["column"] == "param"


def test_text_x_without_a_group_is_the_category_axis_too(tmp_path):
    _ans, out = _plot(tmp_path, {"y": ["value"], "x": "kind", "x_kind": "measure"})
    assert out["kind"] == "candidates"
    code, x, _g = _shapes(out)[0]
    assert (code, x) == ("points_mean", "kind")
    assert not any(c in TREND_CODES for c, _x, _g in _shapes(out))


def test_a_text_x_that_cannot_be_categories_is_not_swapped_for_a_numeric_one(tmp_path):
    """评测里的形状：建议的横轴是取值很多的文字列（`pair`，16 个水平），表里另有一个数值列 `slot`。改前：横轴被静默丢掉、规则挑 `slot` 画折线；
    现在：如实说画不出（`x_not_categorical`），右栏的下拉仍在、横轴一栏显示用户点的那一列（`pair`）。"""
    ans, out = _plot(tmp_path, {"y": ["value"], "x": "pair", "x_kind": "measure", "group": "param"})
    assert ans == {"y": "value", "x": "pair", "group": "param"}
    assert out["kind"] == "nothing" and out["reasons"] == ["x_not_categorical"]
    assert out.get("items") in (None, [])
    assert (
        out["roles"]["x"] == "pair"
    )  # 下拉如实显示所选，与「所选横轴……」那句话对得上（2026-12-05 起；从前是 None）
    assert "slot" in out["roles"]["options"]["x"]  # 用户仍可自己改选数值横轴


def test_the_user_picking_another_x_afterwards_draws_normally(tmp_path):
    """画不出之后用户在右栏改选数值横轴（`answers.x = slot`）：与没有建议时一样照常出图，且不带 x_measure。"""
    f = _param_table(tmp_path)
    out = P.propose(
        f.parent,
        project="p",
        folder="g",
        render="lazy",
        understand=False,
        answers={"y": "value", "x": "slot", "group": "param"},
    )
    assert out["kind"] == "candidates" and _shapes(out)[0][1] == "slot"


def test_numeric_x_with_measure_is_unchanged(tmp_path):
    """对照：数值横轴 + `measure` 的行为不变——回答里带 `x_measure`，散点排第一、不出折线。"""
    ans, out = _plot(tmp_path, {"y": ["value"], "x": "slot", "x_kind": "measure", "group": "kind"})
    assert ans == {"y": "value", "x": "slot", "group": "kind", "x_measure": "slot"}
    assert out["kind"] == "candidates"
    codes = [c for c, _x, _g in _shapes(out)]
    assert codes[0].startswith("scatter") and not set(codes) & TREND_CODES


def test_counter_proof_without_the_text_x_rule_the_numeric_line_comes_back(tmp_path, monkeypatch):
    """反证：回到改前（文字列不算「点名的文字横轴」，横轴被丢掉）——评测里那张编号列折线就回来了，所以上面「画不出」那条不是空转。"""
    monkeypatch.setattr(R, "x_text_pick", lambda s, pick: None)
    f = _param_table(tmp_path)
    values = adf.inspect_data_source(f / "t.csv", None, v2=True)
    ans = P.merge_suggested(
        {},
        P.suggested_answers(
            values, {"y": ["value"], "x": "pair", "x_kind": "measure", "group": "param"}
        ),
    )
    out = P.propose(f.parent, project="p", folder="g", render="lazy", understand=False, answers=ans)
    assert out["kind"] == "candidates"
    code, x, _g = _shapes(out)[0]
    assert code in TREND_CODES and x == "slot"


def test_the_finish_tool_tells_the_model_x_kind_is_not_for_text_columns(monkeypatch):
    # 工具说明只是常量文本；会话对象换成空壳（它的方法这里不会被调用）
    monkeypatch.setattr(prepare_tools, "PrepareSession", lambda envelope: MagicMock())
    (finish,) = [
        t for t in prepare_tools.DataPrepareToolset().tools(MagicMock()) if t.name == "finish"
    ]
    text = finish.schema["properties"]["plot"]["description"]
    assert "x_kind" in text and "text column" in text and "never as a measured value" in text


def _label_run(tmp_path, folder, header, rows, plot):
    f = tmp_path / "proj" / folder
    f.mkdir(parents=True)
    with open(f / "t.csv", "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows([header, *rows])
    values = adf.inspect_data_source(f / "t.csv", None, v2=True)
    ans = P.merge_suggested({}, P.suggested_answers(values, plot))
    return P.propose(
        f.parent, project="p", folder=folder, render="lazy", understand=False, answers=ans
    )


@pytest.mark.parametrize("kind", [None, "measure", "ordered"])
def test_a_label_column_as_x_still_serves_ranking_and_summary_tables(tmp_path, kind):
    """每行一个名字的标签列（不在 `groups` 里）做文字横轴：排序图 / 已汇总的表仍用它当类别轴，不因「文字横轴」被拦成画不出。"""
    xk = {"x_kind": kind} if kind else {}
    out = _label_run(
        tmp_path,
        "rank",
        ["city", "population"],
        [[f"city_{i}", 1000 + i * 37] for i in range(8)],
        {"y": ["population"], "x": "city", **xk},
    )
    assert out["kind"] == "candidates" and _shapes(out)[0][:2] == ("ranking_points", "city")
    out = _label_run(
        tmp_path,
        "summ",
        ["name", "mean", "sd"],
        [[f"g{i}", 10 + i, 1.5] for i in range(4)],
        {"y": ["mean"], "x": "name", **xk},
    )
    assert out["kind"] == "candidates" and _shapes(out)[0][:2] == ("points_err", "name")


def test_the_panel_can_leave_the_unusable_text_x_by_choosing_none_or_another_column(tmp_path):
    """画不出之后，右栏能发出的回答（用户显式给的优先于建议）：改选「无」或另一列都能走出来；只改分组则建议的横轴仍在（仍是画不出）。"""
    f = _param_table(tmp_path)
    values = adf.inspect_data_source(f / "t.csv", None, v2=True)
    sug = P.suggested_answers(
        values, {"y": ["value"], "x": "pair", "x_kind": "measure", "group": "param"}
    )

    def run(explicit):
        ans = {**explicit, **P.merge_suggested(explicit, sug)}
        return P.propose(
            f.parent, project="p", folder="g", render="lazy", understand=False, answers=ans
        )

    assert run({"x": "none"})["kind"] == "candidates"
    assert run({"x": "slot"})["kind"] == "candidates"
    assert run({"group": "kind"})["reasons"] == ["x_not_categorical"]


# =========================================================================== 文字类别横轴 + 取值很多的颜色分组：roles 与 group_levels 口径一致（Codex P2）
def test_roles_group_points_at_the_subset_column_when_a_text_x_is_the_category_axis(tmp_path):
    """建议 `x = kind`（文字类别横轴）+ `group = param`（24 个水平，按子集画）：响应里 `roles.group` 必须就是 `group_levels.column`（`param`），
    否则前端按 `effectiveGroupOf(answers, roles) === group_levels.column` 判「显示」行该不该出现，会把它藏起来。`roles.x` 只是下拉里显示的所选列（`kind`）。"""
    _ans, out = _plot(
        tmp_path, {"y": ["value"], "x": "kind", "x_kind": "measure", "group": "param"}
    )
    assert out["group_levels"]["column"] == "param" and out["group_levels"]["status"] == "subset"
    assert out["roles"]["group"] == out["group_levels"]["column"]
    assert out["roles"]["x"] == "kind"
    assert _shapes(out)[0] == ("points_mean", "kind", "param")  # 画的仍是 x = kind、颜色 = param


def test_user_choice_of_levels_keeps_the_suggested_text_x(tmp_path):
    """右栏改选取值发出的请求只有 `{group, group_keep}`（没有 x）：建议的文字横轴由 `merge_suggested` 补回，图仍是 x = kind、颜色 = param、只画所选水平。"""
    f = _param_table(tmp_path)
    values = adf.inspect_data_source(f / "t.csv", None, v2=True)
    sug = P.suggested_answers(
        values, {"y": ["value"], "x": "kind", "x_kind": "measure", "group": "param"}
    )
    explicit = {"group": "param", "group_keep": ["param_01", "param_04"]}
    ans = {**explicit, **P.merge_suggested(explicit, sug)}
    out = P.propose(f.parent, project="p", folder="g", render="lazy", understand=False, answers=ans)
    assert out["kind"] == "candidates"
    assert _shapes(out)[0] == ("points_mean", "kind", "param")
    assert sorted(out["group_levels"]["keep"]) == ["param_01", "param_04"]
    assert out["roles"]["group"] == "param"
