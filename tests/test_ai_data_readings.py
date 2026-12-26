# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""横轴 / 纵轴是规则猜的时，把另一种说得通的理解也画出来给用户挑（ADR 0178 修订 2026-12-23）。

判据的主语是 `propose` 的响应与提交：推荐那一张逐字不变；多出的那一张标明是哪一种理解；照它的 `answers` 重出，推荐就是它、并给得回去；
用户自己点过列之后不再多给。"""

from __future__ import annotations

import pytest

from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_wide import run

MICE = (
    "Mouse #,WT,Mut,WT ctrl,Mut ctrl\n"
    "1,14.1,13.7,4.2,3.9\n2,15.0,13.9,3.9,5.0\n3,16.0,12.5,4.3,4.7\n4,11.8,15.6,2.5,1.7\n5,13.2,14.4,3.1,2.8\n"
)
RATING = (
    "rating,complaints,learning,advance\n"
    "43,51,39,45\n63,64,54,47\n71,70,69,48\n61,63,47,35\n81,78,66,47\n43,55,44,34\n58,67,56,35\n"
)
SERIES = (
    "time_h,s1,s2,s3\n0,1.1,1.4,0.9\n1,2.3,2.0,2.6\n2,3.1,3.9,3.3\n3,4.4,4.1,4.9\n4,5.2,5.8,5.1\n"
)


def readings(out):
    return {i["reading"]["code"]: i for i in out["items"] if "reading" in i}


def same_top(a, b):
    drop = ("id", "thumbnail_url", "thumbnail_status")
    return all(a[k] == b[k] for k in a if k not in drop)


def test_replicates_side_by_side_are_also_drawn_as_groups(project):
    """鼠标编号列不算数据，列名说自己是组（`WT`）：推荐就是几组比较；按列选的那张紧跟在后面，不拿编号列当横轴（修订 2026-12-23）。"""
    out = run(project, MICE)
    top, alt = out["items"][:2]
    assert top["recommended"] and "reading" not in top
    assert top["values"]["y"] == ["WT", "Mut", "WT ctrl", "Mut ctrl"]
    assert alt["reading"] == {
        "code": "columns",
        "answers": {"x": "WT", "y": ["Mut", "WT ctrl", "Mut ctrl"]},
    }
    taken = run(project, MICE, **alt["reading"]["answers"])
    assert same_top(
        alt | {"recommended": True, "reading": None}, taken["items"][0] | {"reading": None}
    )


def test_replicates_whose_names_say_nothing_are_groups_too(project):
    """三列以上、看不出横轴（维护者 2026-12-25）：推荐是几组比较，按列选与「第一列是结果」的两张仍紧跟在后面，点了就换过去、也换得回来。"""
    plain = (
        MICE.replace("WT ctrl", "C").replace("Mut ctrl", "D").replace("WT", "A").replace("Mut", "B")
    )
    out = run(project, plain)
    top, alt, first = out["items"][:3]
    assert top["recommended"] and top["values"]["stack"] == ["A", "B", "C", "D"]
    assert alt["reading"] == {"code": "columns", "answers": {"x": "A", "y": ["B", "C", "D"]}}
    assert first["reading"] == {"code": "first_result", "answers": {"y": "A"}}
    for other in (alt, first):
        taken = run(project, plain, **other["reading"]["answers"])
        assert same_top(
            other | {"recommended": True, "reading": None}, taken["items"][0] | {"reading": None}
        )
    back = readings(taken)["groups"]
    assert back["reading"]["answers"] == {}
    assert back["values"] == top["values"]


DOSE = "dose,value\n" + "".join(f"{d},{d * 2 + i * 0.7}\n" for d in (1, 2, 3, 4) for i in range(5))


@pytest.mark.parametrize(
    "csv,answers",
    [
        (DOSE, {"wide": "groups", "error": "sem"}),
        (MICE, {"purpose": "distribution"}),
    ],
)
def test_the_offered_figure_is_the_one_taken_with_the_answers_kept(project, csv, answers):
    """已点的误差线种类 / 看图目的跟着走：小图画的就是点它之后得到的推荐。"""
    out = run(project, csv, **answers)
    offered = readings(out)
    assert offered
    kept = {k: v for k, v in answers.items() if k not in ("wide", "x", "y")}
    for code, alt in offered.items():
        taken = run(project, csv, **kept, **alt["reading"]["answers"])
        top = taken["items"][0]
        for key in ("title_code", "why_code", "values", "error"):
            assert alt.get(key) == top.get(key), (code, key)


def test_the_first_column_is_offered_as_the_result(project):
    out = run(project, RATING)
    assert out["items"][0]["values"]["y"] != ["rating"]
    alt = readings(out)["first_result"]
    assert alt["reading"]["answers"] == {"y": "rating"} and alt["values"]["y"] == ["rating"]
    taken = run(project, RATING, **alt["reading"]["answers"])
    assert taken["items"][0]["values"]["y"] == ["rating"]
    assert readings(taken)["groups"]["values"] == out["items"][0]["values"]


def test_an_ordered_first_column_is_an_axis_and_gets_no_other_reading(project):
    assert readings(run(project, SERIES)) == {}


def test_naming_a_column_oneself_ends_the_offers(project):
    assert readings(run(project, MICE, x="WT", y="Mut")) == {}
    assert readings(run(project, RATING, y="advance")) == {}


def test_the_offered_figure_can_be_committed_as_it_is(project):
    """插件里的 Agent 直接按 id 提交这一张：与别的备选同一条路，数据核对照过。"""
    _m, client, _figs, _s = project
    out = run(project, MICE)
    alt = readings(out)["columns"]
    assert client.get(alt["thumbnail_url"]).status_code == 200
    done = commit(client, out["session"], alt["id"])
    assert done.status_code == 200 and done.get_json()["data_check"] == "verified"
