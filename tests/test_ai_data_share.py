# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""话里明说看占比时把计数换算成占比画（ADR 0178 修订 2026-12-15，维护者裁决；评审 RC-P05A / RC-H04）。

判据的主语：推荐的那张图、画进 PDF 的每一段（底、高，百分比），以及「话里没说就照旧」。
"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_purpose as P, ai_data_template as T
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401

CELLS = "cell_type,count\nT cell,412\nB cell,168\nNK,95\nmonocyte,231\nother,94\n"
POSITIVE = "treatment,positive,total\ncontrol,38,400\ndrug_1,61,380\ndrug_2,22,410\ndrug_3,75,395\n"
#: 与 CELLS 同形状、互不相干的计数（RC-P05B）：话里问的是谁最多，不是占比
STRAINS = (
    "strain,colony_count\nE. coli,412\nB. subtilis,168\nS. aureus,95\nP. putida,231\nL. lactis,94\n"
)


def run(project, text, hint, **answers):
    _m, client, figs, _state = project
    (figs / "data").mkdir(exist_ok=True)
    (figs / "data" / "t.csv").write_text(text, encoding="utf-8")
    out = propose(client, render="lazy", understand=False, hint=hint, answers=answers).get_json()
    assert out["kind"] == "candidates", out
    return out


@pytest.mark.parametrize(
    ("hint", "said"),
    [
        ("各类细胞占总体的比例", True),
        ("各处理组阳性所占的比例", True),
        ("看一下构成", True),
        ("share of each cell type", True),
        ("what fraction is positive", True),
        ("不用看比例，比较均值就行", False),
        ("是否需要看构成", False),
        ("哪个菌株长得最多", False),
        ("", False),
        (None, False),
    ],
)
def test_only_explicit_share_wording_counts(hint, said):
    assert P.said_share(hint) is said


def test_counts_of_one_whole_become_one_hundred_percent_bar(project):
    _m, client, figs, _state = project
    out = run(project, CELLS, "各类细胞占总体的比例")
    assert [i["title_code"] for i in out["items"]] == ["stacked_bar"]
    first = out["items"][0]
    done = commit(client, out["session"], first["id"])
    assert done.status_code == 200 and done.get_json()["data_check"] == "verified", done.get_json()
    (script,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    text = script.read_text(encoding="utf-8")
    assert "ONE_WHOLE = True" in text and "YLABEL = 'count (%)'" in text


def test_part_and_whole_become_part_and_remainder(project):
    _m, client, figs, _state = project
    out = run(project, POSITIVE, "各处理组阳性所占的比例")
    assert [i["title_code"] for i in out["items"]] == ["stacked_bar"]
    assert out["roles"]["x"] == "treatment" and out["roles"]["y"] == ["positive"]
    done = commit(client, out["session"], out["items"][0]["id"])
    assert done.status_code == 200 and done.get_json()["data_check"] == "verified", done.get_json()
    (script,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    assert "WHOLE = 'total'" in script.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("text", "hint"),
    [
        (CELLS, None),  # 话里没说
        (CELLS, "不用看比例，比较各类细胞数"),  # 说了不要
        (STRAINS, "哪个菌株长得最多"),  # 同形状、问的是排名
        (POSITIVE, None),
        (
            POSITIVE.replace("drug_2,22,410", "drug_2,422,410"),
            "阳性所占的比例",
        ),  # 有一行部分 > 整体
        (POSITIVE.replace("drug_2,22,410", "drug_2,22,0"), "阳性所占的比例"),  # 整体为 0
        (CELLS.replace("NK,95", "NK,-5"), "各类占比"),  # 负数
        (CELLS.replace("NK,95", "T cell,95"), "各类占比"),  # 名字重复
        (CELLS.replace("NK,95", "NK,"), "各类占比"),  # 缺一格
        ("a,b\n1,2\n3,4\n5,6\n", "占比"),  # 没有名字列
    ],
    ids=[
        "no_hint",
        "negated",
        "ranking",
        "pos_no_hint",
        "part_over_whole",
        "zero_whole",
        "negative",
        "duplicate",
        "missing",
        "no_names",
    ],
)
def test_anything_unclear_is_left_alone(project, text, hint):
    _m, _client, figs, _state = project
    (figs / "data").mkdir(exist_ok=True)
    (figs / "data" / "t.csv").write_text(text, encoding="utf-8")
    _m, client, _f, _s = project
    out = propose(client, render="lazy", understand=False, hint=hint).get_json()
    for item in out.get("items") or []:
        assert "whole" not in (item.get("recipe") or {}) and "one_whole" not in (
            item.get("recipe") or {}
        )
    assert "stacked_bar" not in [i["title_code"] for i in out.get("items") or []]


def test_the_users_own_pick_wins(project):
    out = run(project, POSITIVE, "阳性所占的比例", y=["total"])
    assert "stacked_bar" not in [i["title_code"] for i in out["items"]]


def test_shares_are_percent_of_each_whole():
    one = T.share_data(["k", "n"], [["a", "30"], ["b", "10"]], "k", "n", None, True)
    assert one["cats"] == ["n"] and one["order"] == ["a", "b"]
    assert one["parts"] == {"a": [75.0], "b": [25.0]}
    two = T.share_data(["k", "p", "t"], [["c", "1", "4"], ["d", "3", "3"]], "k", "p", "t", False)
    rest = "t − p"
    assert two["cats"] == ["c", "d"] and two["order"] == ["p", rest]
    assert two["parts"] == {"p": [25.0, 100.0], rest: [75.0, 0.0]}
    bars = T.composition_bars(two, two["order"], True)
    assert bars[rest][1] == [25.0, 100.0]


def _answers(tmp_path, text, hint, columns, picks):
    from tavotto.engine import ai_data_figure as adf, ai_data_roles as R

    p = tmp_path / "t.csv"
    p.write_text(text, encoding="utf-8")
    entry = adf.profile_folder(tmp_path).tables[0]
    values = adf.inspect_data_source(p, v2=True)
    cols = [{"name": c, "role": r} for c, r in columns.items()]
    shape = R.validate_roles_shape({"columns": cols, "picks": picks, "cells": []})
    return R.derive(entry, values, R.Judgement(shape), hint).to_payload("t.csv")["answers"]


POS_ROLES = {"treatment": "group", "positive": "measure", "total": "measure"}


def test_ai_picking_part_and_whole_as_y_does_not_undo_the_shares(tmp_path):
    """真机评测 RC-H04：模型把部分与整体都点成纵轴（6 次里 2 次）→ 不采纳这两项，仍画占比。"""
    a = _answers(
        tmp_path,
        POSITIVE,
        "各处理组阳性所占的比例",
        POS_ROLES,
        {"y": ["positive", "total"], "x": "none"},
    )
    assert "y" not in a and a.get("x") != "none"


def test_without_share_wording_the_ai_picks_are_adopted(tmp_path):
    a = _answers(
        tmp_path, POSITIVE, "比较各组", POS_ROLES, {"y": ["positive", "total"], "x": "none"}
    )
    assert a.get("y") == ["positive", "total"]


def test_an_explicit_veto_of_the_whole_is_respected(tmp_path):
    roles = {**POS_ROLES, "total": "other"}
    a = _answers(tmp_path, POSITIVE, "阳性所占的比例", roles, {"y": ["positive"], "x": "none"})
    assert a.get("y") in ("positive", ["positive"]) and a.get("x") == "none"  # 照旧采纳


@pytest.mark.parametrize(
    ("text", "hint"),
    [
        ("group,pct_viable\nA,62\nB,48\nC,71\nD,55\n", "各组活细胞比例"),  # 已是百分比
        ("group,viable_%\nA,62\nB,48\nC,71\nD,55\n", "各组活细胞比例"),
        ("sample,ratio\nS1,0.32\nS2,0.45\nS3,0.28\n", "比例"),  # 比值，不是计数
        ("group,mean,sd\nA,5.2,0.8\nB,6.1,1.1\nC,4.9,0.6\n", "各组比例"),  # 均值 + SD
        ("group,mean,sd\nA,52,8\nB,61,11\nC,49,6\n", "各组比例"),  # 整数也不行：sd 是误差列
        ("sample,phase_a,phase_b\ns1,70,30\ns2,80,20\ns3,60,40\n", "看各样品的组成"),  # 已是构成
    ],
    ids=["pct_name", "pct_sign", "ratio", "mean_sd", "mean_sd_int", "two_part_composition"],
)
def test_columns_that_are_not_counts_are_not_rescaled(tmp_path, text, hint):
    """话里说了比例、列却不是计数（Codex #2953）：不换算。"""
    from tavotto.engine import ai_data_figure as adf, ai_data_recipe as R

    p = tmp_path / "t.csv"
    p.write_text(text, encoding="utf-8")
    assert R.share_default(adf.inspect_data_source(p, v2=True), hint, {}) is None


def test_a_two_part_composition_keeps_its_own_percentages(project):
    """Codex #2953 P1：每行合计 100 的两列仍按构成图画（原值），不把大的那列当整体。"""
    out = run(project, "sample,phase_a,phase_b\ns1,70,30\ns2,80,20\ns3,60,40\n", "看各样品的组成")
    first = out["items"][0]
    assert first["title_code"] == "stacked_bar"
    assert "whole" not in first["values"] and first["values"]["y"] == ["phase_a", "phase_b"]
