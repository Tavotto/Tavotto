# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""每行是一个整体、其余几列是它的组成部分（每行合计 100 或 1）：堆叠柱为主、并排的柱为备选（外部评审 2026-12-11 P6-3，ADR 0178 修订 2026-12-12）。

判据的主语：推荐那张图的画法与画进 PDF 的每一段（底、高）；拿不准的表一律照旧。
"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as R, ai_data_template as T
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401

PHASES = "sample,anatase_%,rutile_%,brookite_%\nS1,80,15,5\nS2,65,30,5\nS3,40,55,5\nS4,20,78,2\nS5,5,93,2\n"
FRACTIONS = "sample,anatase,rutile,brookite\nS1,0.8,0.15,0.05\nS2,0.65,0.3,0.05\nS3,0.4,0.55,0.05\nS4,0.2,0.78,0.02\nS5,0.05,0.93,0.02\n"


def top(project, text, **answers):
    _m, client, figs, _state = project
    (figs / "data").mkdir(exist_ok=True)
    (figs / "data" / "t.csv").write_text(text, encoding="utf-8")
    out = propose(client, render="lazy", understand=False, answers=answers).get_json()
    assert out["kind"] == "candidates", out
    return out


@pytest.mark.parametrize("text", [PHASES, FRACTIONS], ids=["percent", "fraction"])
def test_parts_of_a_whole_are_stacked_bars(project, text):
    _m, client, figs, _state = project
    out = top(project, text)
    assert [i["title_code"] for i in out["items"]] == ["stacked_bar", "grouped_bar"]
    assert out["roles"]["x"] == "sample" and len(out["roles"]["y"]) == 3
    first = out["items"][0]
    assert first["recommended"]
    thumb = client.get(first["thumbnail_url"])
    assert thumb.status_code == 200, thumb.get_data(as_text=True)[:300]
    done = commit(client, out["session"], first["id"])
    assert done.status_code == 200 and done.get_json()["data_check"] == "verified", done.get_json()
    (script,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    assert "composition_bars(d, PARTS, True)" in script.read_text(encoding="utf-8")


def test_the_side_by_side_bars_are_checked_too(project):
    _m, client, _figs, _state = project
    out = top(project, PHASES)
    second = out["items"][1]
    assert [i["coverage"]["raw_checked"] for i in out["items"]] == [True, True]
    done = commit(client, out["session"], second["id"])
    assert done.status_code == 200 and done.get_json()["data_check"] == "verified", done.get_json()


@pytest.mark.parametrize(
    "text",
    [
        PHASES.replace("S3,40,55,5", "S3,40,45,5"),  # 有一行合计 90
        PHASES.replace("S1,80,15,5", "S1,85,20,-5"),  # 有负数
        PHASES.replace("S2,65,30,5", "S2,65,,5"),  # 缺一格
        PHASES.replace("S2,", "S1,"),  # 名字重复
        "sample,a,b\nS1,40,60\n",  # 只有一行
        "sample,batch,a,b\nS1,x,40,60\nS2,y,50,50\n",  # 两列文字
        "a,b,c\n20,30,50\n10,40,50\n5,45,50\n",  # 没有类别列
    ],
    ids=["total", "negative", "missing", "duplicate", "one_row", "two_text", "no_category"],
)
def test_anything_unclear_is_left_alone(project, text):
    _m, client, figs, _state = project
    (figs / "data").mkdir(exist_ok=True)
    (figs / "data" / "t.csv").write_text(text, encoding="utf-8")
    out = propose(client, render="lazy", understand=False).get_json()
    assert "stacked_bar" not in [i["title_code"] for i in out.get("items") or []]


def test_the_users_own_pick_wins(project):
    codes = [i["title_code"] for i in top(project, PHASES, y="rutile_%")["items"]]
    assert "stacked_bar" not in codes


def test_each_segment_sits_on_the_ones_below():
    d = T.composition_data(
        ["k", "a", "b"], [["S1", "60", "40"], ["S2", "", "100"]], "k", ["a", "b"]
    )
    bars = T.composition_bars(d, ["a", "b"], True)
    assert bars["a"][1:3] == ([0.0, 0.0], [60.0, 0.0]) and bars["b"][1:3] == (
        [60.0, 0.0],
        [40.0, 100.0],
    )
    side = T.composition_bars(d, ["a", "b"], False)
    assert side["b"][1] == [0.0, 0.0] and side["a"][0][0] < side["b"][0][0]


def test_echoing_the_roles_back_keeps_the_stacked_bars(project):
    """右栏回传的、或「读懂数据」自动套用的列角色与构成图一致：仍画构成图；纵轴只勾几个部分 = 只画这几段。"""
    roles = top(project, PHASES)["roles"]
    again = top(project, PHASES, x=roles["x"], y=list(roles["y"]), group="none")
    assert again["items"][0]["title_code"] == "stacked_bar"
    two = top(project, PHASES, x="sample", y=["anatase_%", "rutile_%"])
    assert two["items"][0]["title_code"] == "stacked_bar"
    assert two["roles"]["y"] == ["anatase_%", "rutile_%"]
    other = top(project, PHASES, x="anatase_%")
    assert "stacked_bar" not in [i["title_code"] for i in other["items"]]


def test_a_long_form_composition_from_the_model_is_dropped_not_crashed(tmp_path):
    """模型交的长表写法（值列 + 部分列当 group）：规则认、模板画不出 → 解析时就丢掉并带原因码。"""
    from tavotto.engine import ai_data_figure as adf, ai_data_model as M, ai_data_recipe as R

    (tmp_path / "t.csv").write_text(
        "sample,phase,pct\nS1,anatase,80\nS1,rutile,20\nS2,anatase,60\nS2,rutile,40\n",
        encoding="utf-8",
    )
    profile = adf.profile_folder(tmp_path)
    values = adf.inspect_data_source(tmp_path / "t.csv", None, v2=True)
    long_form = {
        "table": "t.csv",
        "family": "composition",
        "layers": [{"mark": "stacked_bar", "summary": "none", "role": "main"}],
        "x": "sample",
        "y": ["pct"],
        "group": "phase",
        "why": "各相占比",
    }
    kept, dropped, _moves = M.parse_recipes(
        profile, {"recipes": [long_form], "extra": 0}, confirmed=R.Confirmed(), values=values
    )
    assert kept == () and [d.codes for d in dropped] == [(M.NOT_RENDERABLE,)]


def test_a_column_named_in_the_sentence_is_honoured(project):
    """话里只点名一个部分（Codex #2818）：照他说的画那一列，不画构成图；点名其中两个部分 = 只画这两段。"""
    _m, client, figs, _state = project
    (figs / "data").mkdir(exist_ok=True)
    (figs / "data" / "t.csv").write_text(PHASES, encoding="utf-8")
    one = propose(client, render="lazy", understand=False, hint="Plot rutile_%").get_json()
    assert "stacked_bar" not in [i["title_code"] for i in one.get("items") or []]
    two = propose(
        client, render="lazy", understand=False, hint="Compare anatase_% and rutile_%"
    ).get_json()
    assert two["items"][0]["title_code"] == "stacked_bar"
    assert two["items"][0]["values"]["y"] == ["anatase_%", "rutile_%"]


@pytest.mark.parametrize(
    "text, ok", [(PHASES, True), (PHASES.replace("S2,65,30,5", "S2,65,,5"), False)]
)
@pytest.mark.parametrize("mark", ["stacked_bar", "bar"])
def test_a_suggested_stack_is_refused_when_a_part_is_missing(tmp_path, text, ok, mark):
    """AI 给的构成图配方也要每一格都有数：缺的格子不许当成 0 画出来（#2314）。"""
    (tmp_path / "t.csv").write_text(text, encoding="utf-8")
    values = adf.inspect_data_source(tmp_path / "t.csv", v2=True)
    x, *parts = values.columns
    recipe = R.FigureRecipe(
        table="t.csv",
        family="composition",
        x=x,
        y=tuple(parts),
        layers=(R.Layer(mark, "none", "main"),),
        why="parts",
    )
    problems = R.validate_recipe(
        adf.profile_folder(tmp_path),
        recipe,
        confirmed=R.Confirmed("independent", None),
        values=values,
    )
    assert ({p.code for p in problems} == set()) is ok, problems
    assert ok or "roles_invalid" in {p.code for p in problems}
