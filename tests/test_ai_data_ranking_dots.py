# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""横向排序点图（`ranking_dots`，ADR 0178 修订 2026-12-05）：每行一个名字、名字多于 30 个（31–200）、一个数值列。

判据的主语（量的是谁、什么时候量）：

* **量的对象**：`propose` 的响应（候选的 `title_code` / `values` / 顶层 `group_levels` / `nothing` 的 `reasons`）、生成脚本**跑完之后**图上的文字外接框与图幅（真 matplotlib / Agg）、
  数据核对的结论（真 safe worker 走 `commit`）。不是「某个函数被调用过」。
* **边界**：31 / 97 / 200 / 201 个名字；30 个仍走从前的竖向排序图（对照：这条路一个字不变）；编号样（补零 / 不补零）被拒、行序被打乱 / 缺号 / 前缀不同的被放过（明确的用例）。
* **反证**：把 `adf.serial_like` 打成恒 False、把 `adf.label_levels` 打成空、把缺省个数改大，对应的用例变红（`test_counter_proof_*`）。
* 数据全是手写的合成表，名字中性（`item_xxx` / `参数_xxx`），不含任何真实文件的内容；不调用任何外部模型。
"""

from __future__ import annotations

import csv
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_propose as P,
    ai_data_recipe as R,
    ai_data_template as tpl,
)
from tavotto.engine.agent_runner import wires
from tests.test_ai_data_propose import (  # noqa: F401
    checks_of,
    commit,
    needs_worker,
    project,
    propose,
    put,
)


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


#: origin/main 上「没点名横轴」的 >30 个名字（含编号、含 201 个）的表给的备选（只看数值的分布图）：新路径不许改它
MAIN_UNNAMED = ["hist", "ecdf", "box_points_single", "density"]


def _names(n: int, *, label="item_{:03d}") -> list[str]:
    """n 个互不相同、**行序被打乱**（不是逐行加 1）的名字；7 与 31 / 97 / 200 / 201 / 30 互质，所以 `(i * 7) % n` 是一一对应。"""
    return [label.format((i * 7) % n) for i in range(n)]


def _words(n: int) -> list[str]:
    """n 个互不相同、不是编号的名字（`Kabe`、`Lodu`…），行序同 `_names` 一样打乱。"""
    a, b = [c + v for c in "KLMNPRST" for v in "aeiou"], ["be", "du", "fo", "gi", "ha", "ve"]
    return [a[k % 40].capitalize() + b[k // 40] for k in ((i * 7) % n for i in range(n))]


def _rows(names: list[str], *, scale: float = 1.0) -> list[list]:
    """数值互不相同（行序越靠后越大），所以「数值最高的 k 个」是最后 k 行。"""
    return [[nm, round(10 + i * 0.37 * scale, 3)] for i, nm in enumerate(names)]


def _run(f: Path, answers: dict | None = None, **kw) -> dict:
    return P.propose(
        f.parent,
        project="p",
        folder="g",
        render="lazy",
        understand=False,
        answers=answers or {},
        **kw,
    )


def _shapes(out: dict) -> list[tuple[str, object]]:
    return [(i["title_code"], i["values"].get("x")) for i in out.get("items", [])]


def _dots(out: dict) -> dict:
    (item,) = [i for i in out["items"] if i["title_code"] == "ranking_dots"]
    return item


def _recipe_of(resp: dict, code: str) -> R.FigureRecipe:
    """会话里这个备选的配方本体（响应里的 `values` 只是给界面的摘要，不含 `orient` / `order`）。"""
    (it,) = [i for i in resp["items"] if i["title_code"] == code]
    _sess, item = P.get_item("p", resp["session"], it["id"])
    return item.recipe


def _script_of(resp: dict, code: str, tmp: Path | None = None) -> Path:
    (it,) = [i for i in resp["items"] if i["title_code"] == code]
    sess, item = P.get_item("p", resp["session"], it["id"])
    return sess.dir / "tavotto_figures" / f"{item.stem}.py"


# =========================================================================== 边界：31 / 97 / 200 / 201、30 对照
@pytest.mark.parametrize("n", [31, 97, 200])
def test_more_than_30_unique_names_with_one_value_column_draws_the_horizontal_dots_first(
    tmp_path, n
):
    f = _table(tmp_path, f"n{n}", ["name", "value"], _rows(_words(n)))
    out = _run(f)
    assert out["kind"] == "candidates", out.get("reasons")
    assert _shapes(out)[0] == ("ranking_dots", "name")
    rec = _recipe_of(out, "ranking_dots")
    assert rec.orient == "h" and rec.order == "value_desc" and rec.keep_column == "name"
    assert len(rec.keep_levels) == 20 == len(_dots(out)["values"]["group_keep"])  # 缺省 20 个
    assert [c for c, _ in _shapes(out)].count("ranking_dots") == 1
    assert "ranking_points" not in [c for c, _ in _shapes(out)]  # 竖向的那两张只给 ≤ 30 个的表
    assert "ranking_bar" not in [c for c, _ in _shapes(out)]


def test_30_names_still_take_the_vertical_ranking_charts_unchanged(tmp_path):
    """对照：≤ 30 个名字走从前的竖向排序图，配方里没有 `orient` / `keep_*`（维护者 2026-12-04：「这次不换」）。"""
    f = _table(tmp_path, "n30", ["name", "value"], _rows(_names(30)))
    out = _run(f)
    codes = [c for c, _ in _shapes(out)]
    assert codes[0] == "ranking_points" and "ranking_dots" not in codes
    vals = out["items"][0]["values"]
    assert "group_keep" not in vals and "group_levels" not in out
    assert _recipe_of(out, "ranking_points").orient == "v"


def test_201_names_are_not_drawn_when_the_x_is_named_and_fall_back_when_it_is_not(tmp_path):
    """超过 200 个：点名了这一列做横轴 = 如实说画不出（`rank_too_many_labels`，带 `params.max`）；没点名 = 回到从前的结果（只看数值的分布图），不出这张图。"""
    f = _table(tmp_path, "n201", ["name", "value"], _rows(_names(201)))
    named = _run(f, {"x": "name"})
    assert named["kind"] == "nothing" and named["reasons"] == ["rank_too_many_labels"]
    assert named["params"] == {"max": adf.MAX_MANY_LEVELS} == {"max": 200}
    assert not named.get("items")
    plain = _run(f)
    assert plain["kind"] == "candidates" and [c for c, _ in _shapes(plain)] == MAIN_UNNAMED


def test_200_names_named_as_x_draw(tmp_path):
    f = _table(tmp_path, "n200n", ["name", "value"], _rows(_names(200)))
    out = _run(f, {"x": "name"})
    assert out["kind"] == "candidates" and _shapes(out)[0] == ("ranking_dots", "name")


def test_repeated_names_in_a_long_table_are_still_refused_the_old_way(tmp_path):
    """每名多行的长表（40 个水平、每个 3 行）点名当横轴：不是这条路，仍是 `x_not_categorical`。"""
    rows = [[f"lv_{(i * 7) % 40:02d}", 1 + i * 0.1] for i in range(120)]
    f = _table(tmp_path, "rep", ["name", "value"], rows)
    out = _run(f, {"x": "name"})
    assert out["kind"] == "nothing" and out["reasons"] == ["x_not_categorical"]


# =========================================================================== 默认 20、改选到 30、超过 30 被拒
def test_default_is_the_20_highest_and_the_response_says_so(tmp_path):
    f = _table(tmp_path, "d20", ["name", "value"], _rows(_names(97)))
    out = _run(f)
    gl = out["group_levels"]
    top20 = [r[0] for r in _rows(_names(97))][-20:][::-1]
    assert gl["rank"] is True and gl["column"] == "name" and gl["status"] == "subset"
    assert gl["mode"] == "default" and gl["total"] == 97 and gl["shown"] == 20
    assert gl["max_shown"] == 30 and gl["default_shown"] == 20 and gl["truncated"] is False
    assert gl["keep"] == top20  # 数值最高的在前
    assert gl["basis"] == {"code": "group_subset_top", "params": {"total": 97, "shown": 20}}
    assert len(gl["levels"]) == 97 and all(lv["selectable"] for lv in gl["levels"])
    assert _dots(out)["facts"]["drawn"] == 20
    # 没画的行如实报：77 行是「没被选中」，不是缺值
    assert _dots(out)["unplotted"]["count"] == 77


def test_picking_up_to_30_names_redraws_with_exactly_those_names(tmp_path):
    rows = _rows(_names(97))
    f = _table(tmp_path, "p30", ["name", "value"], rows)
    pick = [r[0] for r in rows][:30]  # 数值最低的 30 个：证明按用户选的画，不是按「最高」
    out = _run(f, {"group_keep": pick})
    gl = out["group_levels"]
    assert (
        gl["mode"] == "chosen"
        and gl["shown"] == 30
        and gl["basis"]["code"] == "group_subset_chosen"
    )
    assert set(gl["keep"]) == set(pick)
    assert set(_recipe_of(out, "ranking_dots").keep_levels) == set(pick)
    assert _dots(out)["facts"]["drawn"] == 30


def test_two_picked_names_draw_and_one_is_refused_with_a_definite_code(tmp_path):
    """排序至少要 2 个名字（`adf.MIN_RANK_KEEP`；`_one_row_per_cell` 的「至少两行」护栏不放松）：选 2 个能画；绕过界面直接发 1 个 = `propose_input_invalid`
    （detail 是 `group_keep`），点没点名横轴都一样，不会悄悄退回整份数据的分布图，也不是「什么图都没有」。"""
    rows = _rows(_names(97))
    f = _table(tmp_path, "min2", ["name", "value"], rows)
    names = [r[0] for r in rows]
    two = _run(f, {"group_keep": names[-2:]})
    assert two["kind"] == "candidates" and _shapes(two)[0] == ("ranking_dots", "name")
    assert two["group_levels"]["shown"] == 2 and _dots(two)["facts"]["drawn"] == 2
    for answers in ({"group_keep": names[:1]}, {"x": "name", "group_keep": names[:1]}):
        with pytest.raises(P.ProposeError) as e:
            _run(f, answers)
        assert e.value.code == "propose_input_invalid" and str(e.value).endswith(": group_keep")


def test_counter_proof_min_two_without_the_rule_one_name_falls_back_to_the_whole_data(
    tmp_path, monkeypatch
):
    """反证：把最少个数撤回 1，1 个名字通过选择、却在配方校验里以 `column_type_mismatch` 被剔除——没点名横轴时悄悄退回整份数据的分布图（Codex P2-1 的现象）。"""
    rows = _rows(_names(97))
    f = _table(tmp_path, "min1", ["name", "value"], rows)
    monkeypatch.setattr(adf, "MIN_RANK_KEEP", 1)
    out = _run(f, {"group_keep": [rows[-1][0]]})
    assert "ranking_dots" not in [c for c, _ in _shapes(out)]  # 撤回后：画不出这张图


def test_a_recipe_with_one_kept_name_is_refused_by_the_recipe_check_too(tmp_path):
    prof, values = _entry(tmp_path)
    rec = _rec(prof, keep_column="name", keep_levels=(values.rows[0][0],))
    assert ("group_keep_invalid", "count") in _codes(
        R.validate_recipe(prof, rec, confirmed=R.Confirmed(), values=values)
    )


def test_more_than_30_picked_names_are_refused_and_so_are_unknown_ones(tmp_path):
    rows = _rows(_names(97))
    f = _table(tmp_path, "p31", ["name", "value"], rows)
    names = [r[0] for r in rows]
    with pytest.raises(P.ProposeError) as e:
        _run(f, {"group_keep": names[:31]})
    assert e.value.code == "propose_input_invalid"
    with pytest.raises(P.ProposeError):
        _run(f, {"group_keep": ["item_999"]})
    with pytest.raises(P.ProposeError):
        _run(f, {"group_keep": []})


def test_group_keep_still_needs_a_subset_column_when_there_is_no_label_column(tmp_path):
    """没有「名字很多的标签列」的表：`group_keep` 不成立，仍是从前的 400（分组子集那条路不被放宽）。"""
    f = _table(tmp_path, "nokeep", ["name", "value"], _rows(_names(12)))
    with pytest.raises(P.ProposeError):
        _run(f, {"group_keep": ["item_001"]})


def test_names_up_to_60_characters_are_selectable_and_longer_ones_are_listed_but_not(tmp_path):
    ok, too_long = "甲" * 60, "乙" * 61
    names = [ok, too_long, *[f"item_{(i * 7) % 40:03d}" for i in range(40)]]
    f = _table(
        tmp_path, "long", ["name", "value"], _rows(names, scale=-1.0)
    )  # 越靠前越大：两个长名字排最前
    out = _run(f)
    by = {lv["name"]: lv for lv in out["group_levels"]["levels"]}
    assert by[ok]["selectable"] is True and by[too_long]["selectable"] is False
    assert too_long not in out["group_levels"]["keep"] and ok in out["group_levels"]["keep"]


# =========================================================================== 排序方向与并列的稳定次序
def test_sorted_high_to_low_and_ties_keep_the_table_order(tmp_path):
    names = _names(40)
    rows = [[nm, 100.0 if i % 4 == 0 else 50.0 + (i % 7)] for i, nm in enumerate(names)]
    f = _table(tmp_path, "ties", ["name", "value"], rows)
    out = _run(f)
    keep = out["group_levels"]["keep"]
    # 缺省选中：数值降序 → 行数 → 名字（`level_stats` 的决定性顺序）
    vals = {r[0]: r[1] for r in rows}
    assert [vals[k] for k in keep] == sorted((vals[k] for k in keep), reverse=True)
    tied_top = [k for k in keep if vals[k] == 100.0]
    assert tied_top == sorted(tied_top, key=lambda s: s.casefold())
    # 画出来的类别顺序（脚本里的 `comparison_data`）：值降序；并列的按表里的行序（稳定）
    values = adf.inspect_data_source(f / "t.csv", None, v2=True)
    rec = _recipe_of(out, "ranking_dots")
    shown = R.with_cells_applied(values, rec)
    cats = tpl.comparison_data(
        shown.columns, shown.rows, "name", "value", None, None, "value_desc"
    )["cats"]
    assert [vals[c] for c in cats] == sorted((vals[c] for c in cats), reverse=True)
    order = {nm: i for i, nm in enumerate(names)}
    top = [c for c in cats if vals[c] == 100.0]
    assert [order[c] for c in top] == sorted(order[c] for c in top)


# =========================================================================== 编号样
def test_serial_like_is_the_documented_rule():
    s = adf.serial_like
    assert s([f"run_{i:03d}" for i in range(1, 121)])  # 补零
    assert s([f"run_{i}" for i in range(1, 121)])  # 不补零
    assert s([f"s{i}" for i in range(7, 60)])  # 从别的数起
    assert s([f"run_{i:03d}" for i in range(95, 125)])  # 99 → 100 位数增加但补零的写法前后一致
    # 宁可放过：这些都不是「按行序数数」，不拦
    assert not s(["run_002", "run_001", *[f"run_{i:03d}" for i in range(3, 40)]])  # 行序被打乱
    assert not s([f"run_{i:03d}" for i in range(1, 40) if i != 17])  # 缺号
    assert not s([f"run_{i:03d}" if i % 2 else f"fit_{i:03d}" for i in range(1, 40)])  # 前缀不同
    assert not s([f"run_{i:03d}" for i in range(1, 20)] + ["run_20"])  # 补零写法中途变
    assert not s([f"item_{c}" for c in "abcdefghijklmnopqrstuvwxyzabcdefghi"])  # 没有数字尾巴
    assert not s(["run_001", "run_002"])  # 少于 3 个谈不上
    assert not s([f"run_{i}" for i in range(0, 60, 2)])  # 步长不是 1


@pytest.mark.parametrize("fmt", ["run_{:03d}", "run_{}"], ids=["zero-padded", "unpadded"])
def test_serial_names_are_refused_when_named_and_not_drawn_when_not(tmp_path, fmt):
    rows = [[fmt.format(i), round(5 + (i * 13) % 17 + i * 0.01, 3)] for i in range(1, 121)]
    f = _table(tmp_path, "ser" + fmt[-4:-1], ["name", "value"], rows)
    named = _run(f, {"x": "name"})
    assert named["kind"] == "nothing" and named["reasons"] == ["x_serial_like"]
    assert not named.get("items") and named["roles"]["x"] == "name"
    plain = _run(f)  # 没点名：回到从前的结果（只看数值的分布图），不画编号排序
    # 与 origin/main 逐项相同（2026-12-05 在 main 上实跑：没点名横轴 = 只看数值的四张分布图）
    assert plain["kind"] == "candidates" and [c for c, _ in _shapes(plain)] == MAIN_UNNAMED
    assert "group_levels" not in plain and "reasons" not in plain


def test_shuffled_serial_names_are_let_through_by_design(tmp_path):
    """宁可放过、不错拒（维护者 2026-12-04）：编号的行序被打乱（按数值排过序的表就是这样）时 `serial_like` 不拦，照画。"""
    rows = _rows(_names(120, label="run_{:03d}"))
    f = _table(tmp_path, "shuf", ["name", "value"], rows)
    # 名字只是编号：先看全部的分布，排序图仍在备选里（维护者 2026-12-24 Desk c-58a516dc98）；点了名字列就照点的画
    codes = [c for c, _ in _shapes(_run(f))]
    assert codes[0] == "hist" and "ranking_dots" in codes
    out = _run(f, {"x": "name"})
    assert out["kind"] == "candidates" and _shapes(out)[0] == ("ranking_dots", "name")


def test_a_gap_in_the_numbering_is_let_through_by_design(tmp_path):
    rows = [
        [f"run_{i:03d}", round(5 + (i * 13) % 17 + i * 0.01, 3)] for i in range(1, 122) if i != 60
    ]
    f = _table(tmp_path, "gap", ["name", "value"], rows)
    out = _run(f, {"x": "name"})
    assert out["kind"] == "candidates" and _shapes(out)[0] == ("ranking_dots", "name")


# =========================================================================== 单位不一致：沿用「各取值的单位不同先请用户选」
def test_default_names_with_two_units_ask_the_user_first(tmp_path):
    names = _names(40)
    rows = [[nm, 10 + i, "kcal/mol" if i % 2 else "degree"] for i, nm in enumerate(names)]
    f = _table(tmp_path, "units", ["name", "value", "unit"], rows)
    out = _run(f)
    assert out["kind"] == "nothing" and out["reasons"] == ["group_units_differ"]
    gl = out["group_levels"]
    assert gl["rank"] is True and gl["mode"] == "unselected" and gl["keep"] == []
    assert gl["basis"]["code"] == "group_subset_unselected"
    # 用户自己选定（点名的取值，混不混单位是他的决定）后照常画
    picked = out_names = [lv["name"] for lv in gl["levels"][:5]]
    drawn = _run(f, {"group_keep": picked})
    assert drawn["kind"] == "candidates" and _shapes(drawn)[0] == ("ranking_dots", "name")
    assert set(drawn["group_levels"]["keep"]) == set(out_names)


# =========================================================================== 配方校验（模型 / 手写配方的兜底）
def _entry(tmp_path, n=97):
    f = _table(tmp_path, f"v{n}", ["name", "value"], _rows(_names(n)))
    prof = adf.profile_folder(f)
    values = adf.inspect_data_source(f / "t.csv", None, v2=True, allow_large=True)
    return prof, values


def _rec(prof, **over):
    t = prof.tables[0]
    base = dict(
        table=t.path,
        sheet=t.sheet,
        family="comparison",
        layers=(R.Layer("points", "none", "main"),),
        y=("value",),
        why="ranking_dots",
        x="name",
        order="value_desc",
        orient="h",
    )
    base.update(over)
    return R.FigureRecipe(**base)


def _codes(problems):
    return [(p.code, p.detail) for p in problems]


def test_validate_accepts_the_horizontal_recipe_and_rejects_the_unsupported_shapes(tmp_path):
    prof, values = _entry(tmp_path)
    keep = tuple(values.rows[i][0] for i in range(25))
    ok = _rec(prof, keep_column="name", keep_levels=keep)
    assert R.validate_recipe(prof, ok, confirmed=R.Confirmed(), values=values) == []
    # 不带 keep：97 个名字一张图放不下
    got = R.validate_recipe(prof, _rec(prof), confirmed=R.Confirmed(), values=values)
    assert ("ranking_too_many_items", "97") in _codes(got)
    # 31 个被选的名字
    big = _rec(prof, keep_column="name", keep_levels=tuple(r[0] for r in values.rows[:31]))
    assert ("group_keep_invalid", "count") in _codes(
        R.validate_recipe(prof, big, confirmed=R.Confirmed(), values=values)
    )
    # 横向只给「按值排序的单值点」：不排序 / 多一层 / 柱，都不是
    for bad in (
        _rec(prof, order="as_given", keep_column="name", keep_levels=keep),
        _rec(prof, layers=(R.Layer("bar", "none", "main"),), keep_column="name", keep_levels=keep),
        _rec(
            prof,
            layers=(R.Layer("points", "none", "main"), R.Layer("jitter", "none", "overlay")),
            keep_column="name",
            keep_levels=keep,
        ),
    ):
        got = R.validate_recipe(prof, bad, confirmed=R.Confirmed(), values=values)
        assert got, bad


def test_the_recipe_round_trips_and_vertical_recipes_do_not_gain_an_orient_key(tmp_path):
    prof, values = _entry(tmp_path)
    keep = tuple(values.rows[i][0] for i in range(25))
    rec = _rec(prof, keep_column="name", keep_levels=keep)
    assert R.FigureRecipe.from_dict(rec.to_dict()) == rec
    assert "orient" not in _rec(prof, orient="v", order="as_given").to_dict()
    with pytest.raises(R.RecipeError):
        R.FigureRecipe.from_dict({**rec.to_dict(), "orient": "diagonal"})


def test_label_levels_only_marks_text_columns_with_31_to_200_distinct_names(tmp_path):
    for n, expect in ((30, False), (31, True), (200, True), (201, False)):
        f = _table(tmp_path, f"ll{n}", ["name", "value"], _rows(_names(n)))
        v = adf.inspect_data_source(f / "t.csv", None, v2=True)
        assert ("name" in v.labels) is expect, n
    rows = [[f"lv_{i % 40:02d}", 1.0 + i] for i in range(120)]  # 有重复 = 分组，不是标签
    v = adf.inspect_data_source(
        _table(tmp_path, "ll_rep", ["name", "value"], rows) / "t.csv", None, v2=True
    )
    assert "name" not in v.labels


# =========================================================================== 脚本跑出来的图：名字不裁切、行距够、图高有上限
_MEASURE = r"""
import json, runpy, sys
import matplotlib.pyplot as plt
from matplotlib import font_manager as _fm
# 模拟没有中文字体的 runner（CI 的 Linux 就是这样）：只留 matplotlib 自带的拉丁字体与 Liberation / Times 一类，其余系统字体一律拿掉；
# 这样这些用例的结果不取决于跑它的机器装了哪些字体，用到缺字形的名字会当场告警（用例把告警当失败）
_fm.fontManager.ttflist[:] = [f for f in _fm.fontManager.ttflist if f.name.startswith(("DejaVu", "STIX", "cm", "Liberation", "Times", "Tinos"))]
_fm.fontManager._findfont_cached.cache_clear() if hasattr(_fm.fontManager._findfont_cached, "cache_clear") else None
runpy.run_path(sys.argv[1], run_name="__main__")
fig = plt.gcf(); fig.draw_without_rendering()
ax = fig.axes[0]
W, H = fig.bbox.width, fig.bbox.height
labels = [t for t in ax.get_yticklabels() if t.get_text()]
boxes = [t.get_window_extent() for t in labels]
gaps = [boxes[i].y0 - boxes[i + 1].y1 for i in range(len(boxes) - 1)]  # 上一行的下沿到下一行的上沿
print(json.dumps({
    "n": len(labels), "inches": list(fig.get_size_inches()),
    "inside": all(b.x0 >= -1 and b.x1 <= W + 1 and b.y0 >= -1 and b.y1 <= H + 1 for b in boxes),
    "line": max(b.height for b in boxes), "min_gap": min(gaps) if gaps else None,
    "text": [t.get_text() for t in labels],
    "axes_w": ax.bbox.width, "canvas_w": W, "dpi": fig.dpi,
    "scatter": [[list(map(float, o)) for o in c.get_offsets()] for c in ax.collections],
    "ylim": list(ax.get_ylim()),
}))
"""


def _measure(script: Path, tmp_path: Path) -> dict:
    pytest.importorskip("matplotlib")
    proc = subprocess.run(
        [sys.executable, "-c", _MEASURE, str(script)],
        cwd=script.parent,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "MPLBACKEND": "Agg", "MPLCONFIGDIR": str(tmp_path / "mpl")},
        timeout=180,
    )
    assert proc.returncode == 0, proc.stderr
    assert "Warning" not in proc.stderr, proc.stderr  # 版面放不下的中间轮不留告警
    return json.loads(proc.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("shown", [20, 30])
def test_rows_never_touch_and_the_figure_grows_with_the_rows_within_the_cap(tmp_path, shown):
    rows = _rows(_names(97))
    f = _table(tmp_path, f"h{shown}", ["name", "value"], rows)
    names = [r[0] for r in rows]
    out = _run(f, {"group_keep": names[-shown:]})
    m = _measure(_script_of(out, "ranking_dots"), tmp_path)
    assert m["n"] == shown and m["inside"]
    # 相邻两个名字之间至少 1/3 个行高（与 `ticks_touch` 同一口径）
    assert m["min_gap"] >= m["line"] / 3 - 0.5, m
    assert m["inches"][1] * 25.4 <= tpl.RANK_MAX_HEIGHT_MM + 0.5
    assert m["ylim"] == [shown - 0.5, -0.5]  # 第 0 个（最高的）在最上


def test_taller_with_more_rows(tmp_path):
    rows = _rows(_names(97))
    heights = []
    for shown in (5, 20, 30):
        f = _table(tmp_path, f"g{shown}", ["name", "value"], rows)
        out = _run(f, {"group_keep": [r[0] for r in rows][-shown:]})
        heights.append(_measure(_script_of(out, "ranking_dots"), tmp_path)["inches"][1])
    assert heights[0] < heights[1] < heights[2]


def test_the_points_are_at_value_by_row_position_and_highest_first(tmp_path):
    rows = _rows(_names(40))
    f = _table(tmp_path, "pos", ["name", "value"], rows)
    out = _run(f)
    m = _measure(_script_of(out, "ranking_dots"), tmp_path)
    pts = m["scatter"][0]
    top = sorted((r[1] for r in rows), reverse=True)[:20]
    assert [round(p[0], 3) for p in pts] == [round(v, 3) for v in top]  # 横轴是值、从高到低
    assert [p[1] for p in pts] == list(range(20))  # 纵轴是第几行


def test_very_long_names_are_not_clipped(tmp_path):
    long = [
        f"very_long_force_field_term_name_{i:02d}_" + "x" * 20 for i in range(5)
    ]  # 40+ 个字符（ASCII：不取决于机器装了哪种中文字体）
    names = [*long, *[f"item_{(i * 7) % 40:03d}" for i in range(40)]]
    rows = [[nm, 200 - i] for i, nm in enumerate(names)]  # 长名字都在最高的几个里
    f = _table(tmp_path, "longnames", ["name", "value"], rows)
    out = _run(f)
    assert all(nm in out["group_levels"]["keep"] for nm in long)
    m = _measure(_script_of(out, "ranking_dots"), tmp_path)
    assert all(len(t) >= 40 for t in m["text"][:5]), m["text"][:5]  # 一个字也没省略
    assert m["inside"], m  # 名字的外接框整个在画布里
    assert m["axes_w"] >= 0.3 * m["canvas_w"]  # 名字没有把坐标区挤没


def test_sixty_full_width_characters_are_wrapped_not_clipped(tmp_path):
    """最长的名字（60 个宽字符，比双栏图宽的一半还长）：折成几行，一个字不省略、外接框整个在画布里、行距仍按折后的行高定。
    用 ASCII 的宽字母（`W`）而不是中文：渲染断言不取决于机器装了哪种中文字体（量图的子进程里还拿掉了系统字体，缺字形会当场告警）。"""
    names = [f"{'W' * 54}{(i * 7) % 40:06d}" for i in range(40)]
    rows = [[nm, 100 + i] for i, nm in enumerate(names)]
    f = _table(tmp_path, "wrap", ["name", "value"], rows)
    out = _run(f)
    keep = out["group_levels"]["keep"]
    assert len(keep) == 20 and all(len(k) == 60 for k in keep)
    m = _measure(_script_of(out, "ranking_dots"), tmp_path)
    assert m["inside"] and m["min_gap"] >= m["line"] / 3 - 0.5, m
    assert "".join(m["text"]).replace("\n", "") == "".join(keep), "折行不许省字"
    assert all("\n" in s for s in m["text"]), "最长的名字必须真的折了行"
    assert m["axes_w"] >= 0.3 * m["canvas_w"]


def test_a_log_axis_is_used_only_when_the_drawn_values_span_three_orders(tmp_path):
    names = _names(40)
    rows = [[nm, 10 ** (i / 4)] for i, nm in enumerate(names)]  # 最高的 20 个就跨 4 个多数量级
    f = _table(tmp_path, "log", ["name", "value"], rows)
    assert _recipe_of(_run(f), "ranking_dots").scale == "log_y"
    f2 = _table(tmp_path, "lin", ["name", "value"], _rows(names))
    assert _recipe_of(_run(f2), "ranking_dots").scale == "linear"


# =========================================================================== 脚本：来源注释不收水平清单、来源注释仍可解析
def test_the_script_is_standalone_and_the_source_comment_stays_parsable(tmp_path):
    rows = _rows(_names(97, label="参数名称很长很长的力场项_{:03d}"))
    f = _table(tmp_path, "src", ["name", "value"], rows)
    out = _run(f, {"group_keep": [r[0] for r in rows][-30:]})
    script = _script_of(out, "ranking_dots")
    text = script.read_text(encoding="utf-8")
    assert "KEEP = [" in text and "KEEP_COLUMN = 'name'" in text
    assert "rows = tp.apply_group_keep(header, rows, KEEP_COLUMN, KEEP)" in text
    assert "tp.fit_rank_rows(fig," in text
    head = text.splitlines()[3]
    assert len(head) <= tpl.SOURCE_COMMENT_MAX and head.isascii()
    assert tpl.parse_source_comment(text) == {"data": "../t.csv", "sheet": None}


# =========================================================================== 端到端：propose → commit，数据核对 verified
@needs_worker
def test_end_to_end_renders_commits_and_verifies_the_data(project):
    _, client, figs, _ = project
    rows = [["parameter", "value"], *_rows(_words(97))]
    put(figs, "data/params.csv", rows)
    out = propose(client, render="lazy").get_json()
    assert out["kind"] == "candidates", out
    assert out["items"][0]["title_code"] == "ranking_dots"
    first = out["items"][0]
    thumb = client.get(first["thumbnail_url"])
    assert thumb.status_code == 200 and thumb.data.startswith(b"\x89PNG")
    done = commit(client, out["session"], first["id"]).get_json()
    assert done["task"]["outcome"] == "completed" and done["data_check"] == "verified", done
    assert checks_of(done["task"]["task_id"])["render.figure"] == ("verified", None)
    script = (figs / done["script"]).read_text(encoding="utf-8")
    assert "ORDER = 'value_desc'" in script and "KEEP = [" in script


def test_fingerprints_cover_the_horizontal_points_as_value_by_position(tmp_path):
    """期望指纹按「（值，位置）」算：与脚本里 `ax.scatter(vals, pos)` 的 offsets 同一个顺序（核对在 worker 里逐字节比这两份）。"""
    rows = _rows(_names(40))
    f = _table(tmp_path, "fp", ["name", "value"], rows)
    out = _run(f)
    values = adf.inspect_data_source(f / "t.csv", None, v2=True)
    rec = _recipe_of(out, "ranking_dots")
    got = tpl.expected_fingerprints(values, rec)
    assert [g["part"] for g in got] == ["offsets"]
    top = sorted((r[1] for r in rows), reverse=True)[:20]
    flat = [v for i, val in enumerate(top) for v in (val, float(i))]
    assert got[0]["digest"] == adf.digest(flat, (20, 2))
    # 反过来（位置，值）是竖向的算法：横向的指纹不应与它相同
    assert got[0]["digest"] != adf.digest(
        [v for i, val in enumerate(top) for v in (float(i), val)], (20, 2)
    )


# =========================================================================== 反证：把判据撤回，对应用例变红
def test_counter_proof_without_serial_like_the_numbered_table_is_drawn(tmp_path, monkeypatch):
    rows = [[f"run_{i:03d}", round(5 + (i * 13) % 17 + i * 0.01, 3)] for i in range(1, 121)]
    f = _table(tmp_path, "cp1", ["name", "value"], rows)
    monkeypatch.setattr(adf, "serial_like", lambda names: False)
    out = _run(f, {"x": "name"})
    assert out["kind"] == "candidates" and _shapes(out)[0] == (
        "ranking_dots",
        "name",
    )  # 撤回后编号被画了


def test_counter_proof_without_label_levels_there_is_no_horizontal_chart(tmp_path, monkeypatch):
    f = _table(tmp_path, "cp2", ["name", "value"], _rows(_names(97)))
    monkeypatch.setattr(adf, "label_levels", lambda header, rows, per: {})
    out = _run(f)
    assert "ranking_dots" not in [c for c, _ in _shapes(out)]


def test_counter_proof_the_default_count_is_what_makes_it_20(tmp_path, monkeypatch):
    f = _table(tmp_path, "cp3", ["name", "value"], _rows(_names(97)))
    monkeypatch.setattr(adf, "RANK_DEFAULT_SHOWN", 8)
    assert len(_dots(_run(f))["values"]["group_keep"]) == 8
