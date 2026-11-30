# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""每个类别恰好一行、只有一个数值：排序点图 / 排序条形（`ranking_points` / `ranking_bar`，ADR 0178 修订 2026-11-28）。

判据的主语：

* **触发**（`_ranking_shape`）：这张表的类别列恰好一个、每个类别恰好一行（`_one_row_per_cell`）、画一个数值列、没有配上对的现成误差列、没有有序横轴、2–30 个类别；
  每一条都有反例（同一类别两行、有误差列、有序横轴、31 个类别、有负数时没有条形）；
* **放行有范围**（`validate_recipe`）：标签列（每格都不同的文字列）只对「comparison + order 排序 + 没有 err」放行，并且要求每个名字恰好一行；
  同一份配方在 `as_given` 下仍是 `column_type_mismatch`；
* **顺序**：`ranking_points` 是推荐；`ranking_bar` 在所有含原始点的备选之后（`bar_before_raw_points` 是有意的原则，不为它改落点）。
"""

from __future__ import annotations

import csv
import os
import socket
from dataclasses import replace

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_propose as P,
    ai_data_purpose as purpose,
    ai_data_recipe as R,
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


def read(tmp_path, rows):
    folder = tmp_path / "d"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "t.csv"
    with open(path, "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows(rows)
    profile = adf.profile_folder(folder)
    values = adf.inspect_data_source(path, None, v2=True, allow_large=True)
    return profile, values


def candidates(tmp_path, rows, **kw):
    profile, values = read(tmp_path, rows)
    res = R.default_candidates(profile, confirmed=R.Confirmed(), values=values, **kw)
    assert isinstance(res, R.Candidates), res
    return res


def codes(res):
    return [c.code for c in res.items]


SURVEY = [
    ["选项", "人数"],
    ["非常满意", 48],
    ["满意", 112],
    ["一般", 67],
    ["不满意", 23],
    ["非常不满意", 9],
]
RANK = {"ranking_points", "ranking_bar"}


def labelled(n, name="city", value="people", neg=False):
    return [[name, value]] + [
        [f"c{i:02d}", (i + 1) * 10 * (-1 if neg and i == 2 else 1)] for i in range(n)
    ]


# =========================================================================== 1. 触发
def test_a_one_value_per_category_table_gets_ranked_points_first_then_ranked_bars(tmp_path):
    res = candidates(tmp_path, SURVEY)
    got = codes(res)
    assert got[0] == "ranking_points"
    assert "ranking_bar" in got
    # `bar_before_raw_points`（有意的原则）不为这两张卡改落点：条形在所有含原始点的备选之后，分布备选留着
    assert got.index("ranking_bar") == len(got) - 1
    assert {"ecdf", "box_points_single"} & set(got)
    top = res.items[0].recipe
    assert top.family == "comparison" and top.order == "value_desc" and top.x == "选项"
    assert top.err is None and [(ly.mark, ly.summary) for ly in top.layers] == [("points", "none")]
    bar = next(c.recipe for c in res.items if c.code == "ranking_bar")
    assert [(ly.mark, ly.summary) for ly in bar.layers] == [
        ("bar", "none")
    ] and bar.order == "value_desc"


def test_thirty_categories_still_qualify_thirty_one_do_not(tmp_path):
    assert RANK <= set(codes(candidates(tmp_path / "a", labelled(30))))
    assert not RANK & set(codes(candidates(tmp_path / "b", labelled(31))))


def test_a_negative_value_keeps_the_dots_but_gives_no_bars(tmp_path):
    got = codes(candidates(tmp_path, labelled(6, neg=True)))
    assert got[0] == "ranking_points" and "ranking_bar" not in got


def test_values_spanning_three_decades_get_a_log_axis_and_no_bars(tmp_path):
    """全是正数、最大 / 最小 ≥ 1000：线性轴上只剩最大的那个看得见，点图用对数纵轴；柱从 0 起、配不了对数轴，不给。"""
    wide = [["材料", "电导率"], ["铜", 5.96e7], ["石墨", 7.3e4], ["海水", 4.8], ["玻璃", 1e-12]]
    res = candidates(tmp_path / "a", wide)
    assert codes(res)[0] == "ranking_points" and "ranking_bar" not in codes(res)
    assert res.items[0].recipe.scale == "log_y"
    # 刚好不到三个数量级、有 0、有负数：都是线性轴
    near = [["k", "v"], ["a", 1.0], ["b", 50.0], ["c", 999.0]]
    res = candidates(tmp_path / "b", near)
    assert res.items[0].recipe.scale == "linear" and "ranking_bar" in codes(res)
    edge = [["k", "v"], ["a", 1.0], ["b", 50.0], ["c", 1000.0]]
    assert candidates(tmp_path / "c", edge).items[0].recipe.scale == "log_y"
    zero = [["k", "v"], ["a", 0.0], ["b", 50.0], ["c", 5000.0]]
    res = candidates(tmp_path / "d", zero)
    assert res.items[0].recipe.scale == "linear" and "ranking_bar" in codes(res)
    neg = [["k", "v"], ["a", -1.0], ["b", 50.0], ["c", 5000.0]]
    assert candidates(tmp_path / "e", neg).items[0].recipe.scale == "linear"


def test_the_scale_is_chosen_from_the_values_that_will_be_drawn(tmp_path):
    """用户给夹着文字的格子定了规则（`ND` → 0）：量程按套了规则之后的值判——出现 0 就不是对数轴，点和柱都还在。"""
    rows = [["name", "value"]] + [
        [f"s{i}", v] for i, v in enumerate([0.001, 100, 200, 300, 400, 500, 600, 700, 800, "ND"])
    ]
    rule = R.CellRule("value", "map", (("ND", 0.0),), "skip")
    res = candidates(tmp_path, rows, cells={"value": rule})
    assert isinstance(res, R.Candidates)
    by = {c.code: c.recipe for c in res.items}
    assert by["ranking_points"].scale == "linear" and "ranking_bar" in by
    assert not [d for d in res.dropped if d.code in RANK]


def test_the_label_column_is_reported_as_the_group_role(tmp_path):
    """类别列是「每行一个名字」的文字列时，响应里的列角色如实说它是分组、并放进可选项（右栏才显示得出、换得了）。"""
    res = candidates(tmp_path / "a", SURVEY)
    assert res.items[0].code == "ranking_points"
    assert res.roles["group"] == "选项" and res.roles["options"]["group"][0] == "选项"
    # 不是排序形状的表（同一类别两行）不受影响
    twice = [["k", "v"], ["a", 1], ["a", 2], ["b", 3], ["b", 4]]
    other = candidates(tmp_path / "b", twice)
    assert not RANK & set(codes(other))


def test_a_category_that_appears_twice_is_not_a_ranking(tmp_path):
    rows = [["选项", "人数"], ["甲", 3], ["乙", 5], ["甲", 4], ["丙", 9]]
    assert not RANK & set(codes(candidates(tmp_path, rows)))
    # 15 个名字各两行（不在分组列里）也一样
    twice = [["name", "v"]] + [[f"n{i:02d}", i + 1] for i in range(15)] * 2
    assert not RANK & set(codes(candidates(tmp_path / "t", twice)))


def test_a_paired_error_column_keeps_the_existing_error_bar_cards(tmp_path):
    rows = [
        ["group", "mean", "sd", "n"],
        ["ctrl", 1.2, 0.2, 6],
        ["drugA", 2.4, 0.3, 6],
        ["drugB", 3.1, 0.4, 5],
    ]
    got = codes(candidates(tmp_path, rows))
    assert got[:2] == ["points_err", "bar_err"] and not RANK & set(got)


def test_an_ordered_x_axis_keeps_trend_and_relationship(tmp_path):
    # 每个名字一行、又点了数值横轴：照旧走趋势 / 关系
    rows = [["name", "time_h", "od"]] + [[f"s{i}", i, 0.1 * i + 1] for i in range(1, 9)]
    got = codes(candidates(tmp_path, rows, picks={"y": "od", "x": "time_h"}))
    assert not RANK & set(got) and got[0].startswith(("line", "scatter"))


def test_only_one_numeric_value_is_drawn(tmp_path):
    rows = [["选项", "人数", "占比_pct"]] + [[f"o{i}", i + 1, (i + 1) * 3.5] for i in range(5)]
    res = candidates(tmp_path, rows, picks={"y": ["人数", "占比_pct"]})
    assert not RANK & set(codes(res))


def test_a_blank_value_in_the_middle_is_not_drawn_and_not_a_category(tmp_path):
    rows = [["name", "v"], ["a", 5], ["b", ""], ["c", 2], ["d", 9]]
    res = candidates(tmp_path, rows)
    assert codes(res)[0] == "ranking_points"
    profile, values = read(tmp_path / "v", rows)
    assert (
        R.validate_recipe(profile, res.items[0].recipe, confirmed=R.Confirmed(), values=values)
        == []
    )


# =========================================================================== 2. 放行有范围
def _label_recipe(profile, order, n_labels=15, rows_each=2, mark="points"):
    entry = profile.tables[0]
    return R._recipe(
        entry, "x", "comparison", [(mark, "none", "main")], ["v"], x="name", order=order
    )


def test_the_label_allowance_is_only_for_ranked_comparison_recipes(tmp_path):
    twice = [["name", "v"]] + [[f"n{i:02d}", i + 1] for i in range(15)] * 2
    profile, values = read(tmp_path, twice)
    conf = R.Confirmed()
    asgiven = R.validate_recipe(
        profile, _label_recipe(profile, "as_given"), confirmed=conf, values=values
    )
    assert [p.code for p in asgiven] == ["column_type_mismatch"] and asgiven[0].field == "x"
    # 排序后放行了「标签」，但每个名字有两行：用现成的拒绝码，且点名是「每个名字一行」的判据
    ranked = R.validate_recipe(
        profile, _label_recipe(profile, "value_desc"), confirmed=conf, values=values
    )
    assert [(p.code, p.field, p.detail) for p in ranked] == [
        ("column_type_mismatch", "x", "one_row_per_label")
    ]
    # 别的族不认 label 放行
    trend = replace(_label_recipe(profile, "value_desc"), family="relationship")
    assert any(
        p.field == "x" for p in R.validate_recipe(profile, trend, confirmed=conf, values=values)
    )


def test_too_many_labels_use_the_existing_ranking_code(tmp_path):
    profile, values = read(tmp_path, labelled(31, "name", "v"))
    got = R.validate_recipe(
        profile, _label_recipe(profile, "value_asc"), confirmed=R.Confirmed(), values=values
    )
    assert [(p.code, p.detail) for p in got] == [("ranking_too_many_items", "31")]


def test_a_real_group_column_is_unaffected_by_the_order_field(tmp_path):
    rows = [["g", "v"]] + [[g, i + k] for i, g in enumerate("aab" * 3) for k in range(2)]
    profile, values = read(tmp_path, rows)
    entry = profile.tables[0]
    for order in ("as_given", "value_desc"):
        rec = R._recipe(
            entry, "x", "comparison", [("points", "none", "main")], ["v"], x="g", order=order
        )
        assert R.validate_recipe(profile, rec, confirmed=R.Confirmed(), values=values) == []


def test_rank_recipes_drop_the_bars_when_a_value_is_negative_even_if_handwritten(tmp_path):
    profile, values = read(tmp_path, labelled(5, "name", "v", neg=True))
    rec = R._recipe(
        profile.tables[0],
        "x",
        "comparison",
        [("bar", "none", "main")],
        ["v"],
        x="name",
        order="value_desc",
    )
    assert "bar_baseline_invalid" in [
        p.code for p in R.validate_recipe(profile, rec, confirmed=R.Confirmed(), values=values)
    ]


# =========================================================================== 3. 顺序 / 目的 / 闭集
def test_candidate_codes_are_registered_and_belong_to_compare_groups():
    assert RANK <= set(R.CANDIDATE_CODES)
    items = [
        R.Candidate("ranking_points", SimpleFamily("comparison")),
        R.Candidate("ecdf", SimpleFamily("distribution")),
    ]
    res = purpose.resolve(items, None)
    assert res.code == "compare_groups" and [c.code for c in res.items] == [
        "ranking_points",
        "ecdf",
    ]
    assert set(res.options) == {"compare_groups", "distribution"}
    # 没人点目的时不给任何「为什么不是它」；用户点了「看分布」，排序图才是「回答另一个问题」
    assert purpose.why_not("ranking_bar", "compare_groups", "user") is None
    assert purpose.why_not("ranking_bar", "compare_groups", "data") is None
    assert (
        purpose.why_not("ranking_points", "distribution", "user")["code"] == "answers_other_purpose"
    )
    assert purpose.why_not("ranking_points", "distribution", "data") is None


class SimpleFamily:
    def __init__(self, family):
        self.family = family


# =========================================================================== 4. 端到端（真 app + 真 safe worker）
@needs_worker
def test_ranked_points_end_to_end_renders_commits_and_verifies(project):
    _, client, figs, _ = project
    put(figs, "data/survey.csv", SURVEY)
    out = propose(client, render="lazy").get_json()
    assert out["kind"] == "candidates", out
    by = {i["title_code"]: i for i in out["items"]}
    assert out["items"][0]["title_code"] == "ranking_points" and by["ranking_points"]["recommended"]
    assert out["items"][-1]["title_code"] == "ranking_bar"
    assert (
        by["ranking_points"]["facts"]["drawn"] == 5
        and by["ranking_points"]["unplotted"]["count"] == 0
    )
    assert "error_column" not in by["ranking_points"]
    for code in ("ranking_points", "ranking_bar"):
        thumb = client.get(by[code]["thumbnail_url"])
        assert thumb.status_code == 200 and thumb.data.startswith(b"\x89PNG"), thumb.get_json()
    done = commit(client, out["session"], by["ranking_points"]["id"]).get_json()
    assert done["task"]["outcome"] == "completed" and done["data_check"] == "verified", done
    assert checks_of(done["task"]["task_id"])["render.figure"] == ("verified", None)
    script = (figs / done["script"]).read_text(encoding="utf-8")
    assert "ORDER = 'value_desc'" in script


def _tick_labels(script, tmp_path):
    """跑生成的脚本，量横轴类别名：`(转了多少度, 字号, 相邻两个名字有没有相碰)`。"""
    import json
    import subprocess
    import sys

    code = f"""
import json, runpy
import matplotlib.pyplot as plt
runpy.run_path({str(script)!r}, run_name="__main__")
fig = plt.gcf(); fig.draw_without_rendering()
ticks = fig.axes[0].get_xticklabels()
boxes = [t.get_window_extent() for t in ticks]
rot = ticks[0].get_rotation()
if rot == 45:  # 斜放：外接框天然相交，量的是相邻两行字之间垂直于字的距离（步长 × sin 45°）够不够一行字高
    ax = fig.axes[0]
    step = abs(ax.transData.transform((1, 0))[0] - ax.transData.transform((0, 0))[0])
    clash = step * 0.7071 < ticks[0].get_fontsize() * fig.dpi / 72
else:
    clash = any(a.overlaps(b) for a, b in zip(boxes, boxes[1:]))
print(json.dumps([rot, ticks[0].get_fontsize(), bool(clash)]))
"""
    out = subprocess.run(
        [sys.executable, "-c", code],
        cwd=script.parent,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "MPLBACKEND": "Agg", "MPLCONFIGDIR": str(tmp_path / "mpl")},
        timeout=60,
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize(
    ("n", "name", "turned"),
    [
        (4, "c{:02d}", 0.0),
        (8, "catalyst-{:02d}", 45.0),
        (20, "样品 {:02d}", 90.0),
        (30, "城市{:02d}", 90.0),
    ],
)
def test_crowded_category_names_are_turned_and_never_overlap(tmp_path, n, name, turned):
    """名字横着摆不相碰就不动；相碰时少的斜放、多的竖放并把字号收到放得下（不小于 5 pt）——画出来相邻的名字不相交。"""
    pytest.importorskip("matplotlib")
    root = tmp_path / "proj"
    (root / "data").mkdir(parents=True)
    with open(root / "data" / "t.csv", "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows(
            [["name", "value"]] + [[name.format(i), 10 + 3 * i] for i in range(n)]
        )
    resp = P.propose(root, project="p", folder="data", render="lazy", understand=False)
    for code in ("ranking_points", "ranking_bar"):
        it = next(i for i in resp["items"] if i["title_code"] == code)
        sess, item = P.get_item("p", resp["session"], it["id"])
        rotation, size, overlap = _tick_labels(
            sess.dir / "tavotto_figures" / f"{item.stem}.py", tmp_path
        )
        assert rotation == turned and size >= 5.0 and not overlap, (code, rotation, size, overlap)
