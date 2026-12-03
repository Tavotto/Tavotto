"""数据出图：分组的各取值单位明显不同时，不默认画「峰值最高的几个」，先请用户选（ADR 0178 修订 2026-12-04；接 #2547 的 `group_levels`）。

判据的主语与边界：

* **量的对象**：缺省要画的那几个水平（`level_stats` 排出来的前 8 个）的行上，表里**名字明说是单位的列**（`unit` / `units` / `uom` / `单位`）写着几种不同的非空单位。
  不看数量级（同一种单位下各物种的计数也能差几十倍，量级差不是可靠信号）、不按取值猜哪一列是单位。
* **触发的结果**：`kind == "nothing"`，`reasons == ["group_units_differ"]`，`group_levels.mode == "unselected"`（`keep` 为空、全部水平照列，右栏的多选行照常出现），
  响应里带 `roles`。**不触发**的（同单位多物种、没有单位列、单位格大多没写且只有一种）与改前逐项相同。
* **用户选定之后照常画**：带 `answers.group_keep`（`mode == "chosen"`）就是普通的子集图，不再拦——用户点名的水平，混不混单位是他的决定。
* 数据全是人工合成的小表，不含任何真实文件的内容。
* 反证：把 `adf.mixed_units` 打成恒 False（回到改前），「量纲各异」那条变红（`test_counter_proof_*`）。
"""

from __future__ import annotations

import csv
import socket
from pathlib import Path

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_propose as P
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


def _run(tmp_path: Path, header, rows, plot: dict, extra: dict | None = None) -> dict:
    f = tmp_path / "proj" / "g"
    f.mkdir(parents=True)
    with open(f / "t.csv", "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows([header, *rows])
    values = adf.inspect_data_source(f / "t.csv", None, v2=True)
    ans = P.merge_suggested({}, P.suggested_answers(values, plot))
    ans.update(extra or {})
    return P.propose(
        f.parent, project="p", folder="g", render="lazy", understand=False, answers=ans
    )


def _parameters(n=20, unit_names=("kcal/mol", "degree", "angstrom")):
    """20 个量纲各异的参数，每个 6 行；单位格逐行写着它的单位。"""
    return [
        [f"param_{pi:02d}", j + 1, round(10 + pi * 9.3 + j, 3), unit_names[pi % len(unit_names)]]
        for pi in range(n)
        for j in range(6)
    ]


PLOT = {"y": ["value"], "x": "idx", "group": "param"}
HEADER = ["param", "idx", "value", "unit"]


def test_units_differ_among_the_default_levels_asks_the_user_to_choose_first(tmp_path):
    out = _run(tmp_path, HEADER, _parameters(), PLOT)
    assert out["kind"] == "nothing" and out["reasons"] == ["group_units_differ"]
    gl = out["group_levels"]
    assert (gl["status"], gl["mode"], gl["keep"], gl["shown"]) == ("subset", "unselected", [], 0)
    assert gl["total"] == 20 and len(gl["levels"]) == 20  # 全部水平照列，供右栏多选
    assert gl["basis"]["code"] == "group_subset_unselected"
    assert out["roles"]["group"] == "param"  # 右栏的下拉仍给
    assert not out.get("items")


def test_after_the_user_chooses_levels_it_draws_as_usual(tmp_path):
    out = _run(tmp_path, HEADER, _parameters(), PLOT, {"group_keep": ["param_00", "param_03"]})
    assert out["kind"] == "candidates"
    assert out["group_levels"]["mode"] == "chosen"
    assert sorted(out["group_levels"]["keep"]) == ["param_00", "param_03"]
    assert out["items"][0]["title_code"] == "line_points"


def test_same_unit_species_are_not_held_back(tmp_path):
    """同量纲多物种（计数）：单位列只有一种单位——量级差得再多也照旧默认画峰值最高的 8 个（#2547 的行为不变）。"""
    rows = [
        [f"sp_{pi:02d}", j + 1, round(100 * (pi + 1) / (1 + j * 0.1), 3), "count"]
        for pi in range(17)
        for j in range(20)
    ]
    out = _run(
        tmp_path,
        ["species", "step", "n", "unit"],
        rows,
        {"y": ["n"], "x": "step", "group": "species"},
    )
    assert out["kind"] == "candidates"
    assert out["group_levels"]["mode"] == "default" and out["group_levels"]["shown"] == 8


def test_no_unit_column_means_no_guess(tmp_path):
    """没有单位列：不按数量级猜（量纲各异的参数表如果没有单位列，这里与改前一样默认画前 8 个）。"""
    rows = [[p, i, v] for p, i, v, _u in _parameters()]
    out = _run(tmp_path, ["param", "idx", "value"], rows, PLOT)
    assert out["kind"] == "candidates" and out["group_levels"]["mode"] == "default"


def test_unit_cells_left_empty_do_not_count(tmp_path):
    """单位格大多没写、写了的又只有一种：不算「单位不同」（没写就不知道，不猜）。"""
    rows = [
        [f"p_{pi:02d}", j + 1, round(10 + pi, 3), "eV" if pi % 2 else ""]
        for pi in range(14)
        for j in range(5)
    ]
    out = _run(tmp_path, ["param", "idx", "value", "units"], rows, PLOT)
    assert out["kind"] == "candidates" and out["group_levels"]["mode"] == "default"


def test_the_unit_column_is_recognised_by_its_name_only():
    cols = ["param", "value", "Unit"]
    assert adf.unit_column(cols) == "Unit"
    assert adf.unit_column(["param", "value", "units_note"]) is None  # 名字里含 unit 不算
    assert adf.unit_column(["_UNITS_", "value"]) == "_UNITS_"
    assert adf.unit_column(["单位", "value"]) == "单位"
    assert adf.unit_column(["unit", "value"], skip=["unit"]) is None


def test_only_the_default_levels_are_judged(tmp_path):
    """判的是缺省要画的那几个水平：另一种单位只出现在峰值很低、不在前 8 个里的水平上时不拦。"""
    rows = _parameters(20, unit_names=("kcal/mol",))
    # 最后几个参数（峰值最高，在前 8 里）都是 kcal/mol；把峰值最低的两个水平改成另一种单位
    for r in rows:
        if r[0] in ("param_00", "param_01"):
            r[3] = "degree"
    out = _run(tmp_path, HEADER, rows, PLOT)
    assert out["kind"] == "candidates" and out["group_levels"]["mode"] == "default"
    assert "param_00" not in out["group_levels"]["keep"]


def test_counter_proof_without_the_unit_rule_the_mixed_chart_is_drawn(tmp_path, monkeypatch):
    """反证：回到改前（不判单位）——量纲各异的参数被默认画成一张「前 8 个」的混合图，上面第一条不是空转。"""
    monkeypatch.setattr(adf, "mixed_units", lambda *a, **k: False)
    out = _run(tmp_path, HEADER, _parameters(), PLOT)
    assert out["kind"] == "candidates"
    assert out["group_levels"]["mode"] == "default" and out["group_levels"]["shown"] == 8


def test_text_category_x_plus_units_differ_group_can_be_chosen_and_drawn(tmp_path):
    """组合情形：建议 `x = family`（文字类别横轴）+ `group = param`（20 个单位不一的水平）→ `nothing` + `unselected`，且 `roles.group` 就是
    `group_levels.column`（前端据此显示「显示」行）；用户只发 `{group, group_keep}`，建议的文字横轴被补回，选定后照常画（x = family、颜色 = param）。"""
    rows = [[*r, ["a", "b", "c"][int(r[0][-2:]) % 3]] for r in _parameters()]
    header = [*HEADER, "family"]
    plot = {"y": ["value"], "x": "family", "x_kind": "measure", "group": "param"}
    out = _run(tmp_path, header, rows, plot)
    assert out["kind"] == "nothing" and out["reasons"] == ["group_units_differ"]
    assert out["roles"]["group"] == out["group_levels"]["column"] == "param"
    (tmp_path / "again").mkdir()
    f = tmp_path / "proj" / "g"
    values = adf.inspect_data_source(f / "t.csv", None, v2=True)
    sug = P.suggested_answers(values, plot)
    explicit = {"group": "param", "group_keep": ["param_00", "param_03"]}
    ans = {**explicit, **P.merge_suggested(explicit, sug)}
    drawn = P.propose(
        f.parent, project="p", folder="g", render="lazy", understand=False, answers=ans
    )
    assert drawn["kind"] == "candidates"
    first = drawn["items"][0]
    assert first["values"].get("x") == "family" and first["values"].get("group") == "param"
