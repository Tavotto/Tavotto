"""没有一列是共用横轴的宽表（issue #3494，ADR 0178 修订 2026-12-25）。

判据的主语：什么都没点时的首选图。几个指标各有同样的几组 → 按组比较，不把第一组的测量值当横轴；各组自带一列名字认不出的横轴 → 每组对着自己的横轴画。
"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_conventions as C, ai_data_figure as adf, ai_data_recipe as R
from tests.test_ai_data_propose import project, propose, put  # noqa: F401

SAME = (
    "Fig. 6h · SAM size (μm2) · WT,Fig. 6h · SAM size (μm2) · CLV3::NOA1,"
    "Fig. 6i · CLV3 domain (μm2) · WT,Fig. 6i · CLV3 domain (μm2) · CLV3::NOA1\n"
    "1937,4237,437,467\n1758,4158,508,458\n1845,4345,545,445\n1790,4210,490,481\n"
)
OTHER_UNIT = (
    "Length (mm) · WT,Length (mm) · KO,Mass (g) · WT,Mass (g) · KO\n"
    "5.1,6.2,0.51,0.72\n4.8,6.9,0.55,0.70\n5.5,6.4,0.49,0.77\n5.0,6.6,0.53,0.69\n"
)
OWN = "smooth · s,smooth · fMT,rough · s,rough · fMT\n" + "".join(
    f"{i / 10},{i * 0.9 + (i % 3) / 5},{i / 7},{i * 1.3 - (i % 2) / 4}\n" for i in range(1, 8)
)


def first(tmp_path, text):
    p = tmp_path / "t.csv"
    p.write_text(text, encoding="utf-8")
    values = adf.inspect_data_source(p, v2=True)
    entry = adf.TableEntry("t.csv", values.sheet, False, values)
    got = R.default_candidates(
        adf.FolderProfile((entry,), (), False, None),
        table="t.csv",
        confirmed=R.Confirmed(),
        values=values,
    )
    return values, got


def test_two_quantities_with_the_same_groups_are_compared_not_joined_into_a_trend(tmp_path):
    values, got = first(tmp_path, SAME)
    rec = got.items[0].recipe
    assert rec.family == "comparison" and rec.stack == tuple(values.columns)
    assert rec.stack_factors == ("SAM size (μm2)",) * 2 + ("CLV3 domain (μm2)",) * 2  # 去掉图号
    assert rec.stack_labels == ("WT", "CLV3::NOA1") * 2
    assert not any(c.recipe.family == "trend" for c in got.items)


def test_quantities_in_different_units_never_share_an_axis(tmp_path):
    values, got = first(tmp_path, OTHER_UNIT)
    cols = tuple(values.columns)
    assert [c.recipe.stack for c in got.items[:2]] == [cols[:2], cols[2:]]  # 两个指标都排在前面
    assert {c.recipe.stack for c in got.items} == {cols[:2], cols[2:]}


def test_far_apart_magnitudes_are_drawn_apart_even_in_one_unit(tmp_path):
    text = SAME.replace(",437,467", ",4,5").replace(",508,458", ",5,4")
    text = text.replace(",545,445", ",5,6").replace(",490,481", ",4,6")
    values, got = first(tmp_path, text)
    cols = tuple(values.columns)
    assert {c.recipe.stack for c in got.items} == {cols[:2], cols[2:]}


@pytest.mark.parametrize(
    "cols",
    [
        ("Time (s) · WT", "Time (s) · KO", "Signal (mV) · WT", "Signal (mV) · KO"),  # 横轴的叫法
        ("Length · WT", "Length · KO", "Mass · WT", "Mass · KO"),  # 没写单位：可能是两种样品
        ("Length (mm) · A", "Length (mm) · B", "Mass (g) · A", "Mass (g) · B"),  # 没有对照
        ("Length (mm) · WT", "Mass (g) · WT", "Length (mm) · KO", "Mass (g) · KO"),  # 按组排
        ("Length (mm) · WT", "Length (mm) · SD", "Mass (g) · WT", "Mass (g) · SD"),  # 误差列
    ],
)
def test_without_clear_names_nothing_is_claimed(cols):
    assert C.quantity_groups(cols) is None


def test_an_ordered_first_quantity_is_left_alone(tmp_path):
    """第一个指标的各列都排好了序：它可能是各组的横轴，不断言是测量值。"""
    text = OTHER_UNIT.split("\n")[0] + "\n1,1,3,4\n2,2,5,4\n3,3,4,6\n4,4,6,5\n"
    values, _got = first(tmp_path, text)
    assert R.quantity_blocks(values) is None and R.named_groups(values) is None


def test_each_group_is_drawn_against_its_own_unnamed_axis(tmp_path):
    values, got = first(tmp_path, OWN)
    rec = got.items[0].recipe
    assert rec.family == "trend"
    assert rec.stack_xs == (values.columns[0], values.columns[2])
    assert rec.stack == (values.columns[1], values.columns[3])


@pytest.mark.parametrize(
    "header",
    [
        "A · before,A · after,B · before,B · after",  # 先后两次测量
        "A · mean,A · SD,B · mean,B · SD",  # 统计量
        "length · WT,length · KO,mass · WT,mass · KO",  # 下层是组名
        "A · m1,A · m2,B · m1,B · m2",  # 编号
    ],
)
def test_names_that_say_otherwise_are_not_axes(tmp_path, header):
    values, _got = first(tmp_path, header + "\n" + OWN.split("\n", 1)[1])
    assert not R._own_axes(values)


def test_an_unordered_or_short_first_column_is_not_an_axis(tmp_path):
    rows = OWN.strip().split("\n")
    shuffled = "\n".join([rows[0], rows[3], rows[1], rows[5], rows[2], rows[4]]) + "\n"
    assert not R._own_axes(first(tmp_path, shuffled)[0])
    assert not R._own_axes(first(tmp_path, "\n".join(rows[:5]) + "\n")[0])


def test_axes_running_in_opposite_directions_are_not_axes(tmp_path):
    rows = [r.split(",") for r in OWN.strip().split("\n")]
    back = [r[2] for r in rows[:0:-1]]
    text = "\n".join(
        [",".join(rows[0]), *(",".join([*r[:2], b, r[3]]) for r, b in zip(rows[1:], back))]
    )
    assert not R._own_axes(first(tmp_path, text + "\n")[0])


def test_each_quantity_keeps_its_own_identity_in_the_response(project):  # noqa: F811
    """两个指标的标题码相同：响应里带指标名，界面按它分开两张（Codex #3534）。"""
    _m, client, figs, _ = project
    put(figs, "data/t.csv", [r.split(",") for r in OTHER_UNIT.strip().split("\n")])
    got = propose(client, table="t.csv", render="lazy").get_json()
    named = [(i["title_code"], i.get("quantity")) for i in got["items"] if not i.get("reading")]
    assert {q for _t, q in named} == {"Length (mm)", "Mass (g)"}
    assert len(set(named)) == len(named)
