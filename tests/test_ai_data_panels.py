# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""几列单位不同、或有的是 [0, 1] 的比例有的不是：上下分格、共用横轴（外部评审 2026-12-11 P6-4，ADR 0178 修订 2026-12-12）。

判据的主语：推荐那张图的画法、每一列画在第几格、画进 PDF 的数据核对；同一个量的宽表曲线一律照旧。
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from tavotto.engine import ai_data_recipe as R
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401

LOG = "epoch,train_loss,val_loss,train_acc,val_acc\n" + "".join(
    f"{e},{2.2 / e:.4f},{2.4 / e:.4f},{1 - 0.8 / e:.4f},{1 - 0.9 / e:.4f}\n" for e in range(1, 13)
)
UNITS = "time_h,glucose_mM,insulin_pM\n0,5.1,37.0\n3,6.2,39.6\n6,6.4,45.0\n9,7.5,43.3\n12,8.1,37.7\n15,8.6,36.5\n"


def top(project, text, **answers):
    _m, client, figs, _state = project
    (figs / "data").mkdir(exist_ok=True)
    (figs / "data" / "t.csv").write_text(text, encoding="utf-8")
    out = propose(client, render="lazy", understand=False, answers=answers).get_json()
    assert out["kind"] == "candidates", out
    return out


@pytest.mark.parametrize(
    ("text", "panels"),
    [(LOG, [0, 0, 1, 1]), (UNITS, [0, 1])],
    ids=["fraction_vs_not", "units"],
)
def test_columns_on_different_scales_go_into_stacked_panels(project, text, panels):
    _m, client, _figs, _state = project
    out = top(project, text)
    first = out["items"][0]
    assert first["title_code"] == "trend_facets"
    assert first["values"]["panels"] == panels
    assert out["roles"]["y"] == first["values"]["y"]
    done = commit(client, out["session"], first["id"])
    assert done.status_code == 200 and done.get_json()["data_check"] == "verified", done.get_json()


def test_echoing_the_roles_back_keeps_the_panels(project):
    roles = top(project, UNITS)["roles"]
    again = top(project, UNITS, x=roles["x"], y=list(roles["y"]), group="none")
    assert again["items"][0]["title_code"] == "trend_facets"
    one = top(project, UNITS, y="glucose_mM")
    assert "trend_facets" not in [i["title_code"] for i in one["items"]]
    loss_only = top(project, LOG, y=["train_loss", "val_loss"])
    assert "trend_facets" not in [i["title_code"] for i in loss_only["items"]]


@pytest.mark.parametrize(
    "text",
    [
        "t,a,b,c\n0,1.2,3.4,5.0\n1,1.5,3.9,5.5\n2,1.9,4.2,6.1\n",  # 同一个量的三条曲线
        "t,a,b\n0,0.2,0.9\n1,0.3,1.4\n2,0.5,1.8\n",  # 没单位：b 越过 1，看着像同一个量，但判据只看 [0, 1]——两格
        "wavelength_nm,A_mV,B_mV\n400,1,2\n500,2,3\n600,3,4\n",  # 单位相同
        "t,a_mV,b\n0,1,0.2\n1,2,0.3\n2,3,0.4\n",  # 只有一列认得出单位
        "t,a,b\n2,0.1,5\n1,0.2,6\n3,0.3,7\n",  # 横轴不递增
        "t,mean,sd\n0,2.1,0.3\n1,2.9,0.4\n2,3.6,0.2\n",  # 已汇总：误差列不是另一个量
    ],
    ids=[
        "same_quantity",
        "fraction_split",
        "same_unit",
        "half_units",
        "unordered_x",
        "error_column",
    ],
)
def test_what_is_and_is_not_split(project, text):
    codes = [i["title_code"] for i in top(project, text)["items"]]
    assert ("trend_facets" in codes) == text.startswith("t,a,b\n0,0.2")


def test_the_panel_shape_is_checked():
    rec = R.FigureRecipe(
        table="t.csv",
        family="trend",
        layers=(R.Layer("line", "none", "main"),),
        y=("a", "b"),
        why="x",
        x="t",
    )
    for bad in ((0,), (0, 0), (1, 2), (0, 2)):
        assert R._panel_problems(replace(rec, panels=bad)), bad
    assert R._panel_problems(replace(rec, panels=(0, 1), group="g"))
    assert R._panel_problems(replace(rec, family="relationship", panels=(0, 1)))
    assert not R._panel_problems(replace(rec, panels=(1, 0)))
    with pytest.raises(R.RecipeError):  # 模型写不出这个键
        R.FigureRecipe.from_dict({**rec.to_dict(), "panels": [0, 1]})


def test_a_column_named_in_the_sentence_is_honoured(project):
    """话里只点名一列：照他说的画那一列，不分格；点名分在两格的两列 = 只画这两列、仍分格。"""
    _m, client, figs, _state = project
    (figs / "data").mkdir(exist_ok=True)
    (figs / "data" / "t.csv").write_text(LOG, encoding="utf-8")
    one = propose(client, render="lazy", understand=False, hint="Plot val_loss").get_json()
    assert "trend_facets" not in [i["title_code"] for i in one.get("items") or []]
    two = propose(
        client, render="lazy", understand=False, hint="Plot val_loss and val_acc over epoch"
    ).get_json()
    assert two["items"][0]["title_code"] == "trend_facets"
    assert two["items"][0]["values"]["y"] == ["val_loss", "val_acc"]


LEADING = "index,epoch,loss,accuracy\n" + "".join(
    f"{i},{i + 1},{2.0 / (i + 1):.3f},{1 - 0.5 / (i + 1):.3f}\n" for i in range(8)
)
TRAILING = "epoch,loss,accuracy,index\n" + "".join(
    f"{i + 1},{2.0 / (i + 1):.3f},{1 - 0.5 / (i + 1):.3f},{i}\n" for i in range(8)
)


@pytest.mark.parametrize(
    ("text", "hint"),
    [
        (LEADING, None),  # 带行号列的导出（Codex #2819）：行号不当横轴，epoch 不当成一个量
        (TRAILING, None),
        (UNITS, "Plot the correlation between glucose_mM and insulin_pM"),  # 问两列之间的关系
    ],
    ids=["leading_index", "trailing_index", "pairwise"],
)
def test_indexed_exports_and_pairwise_questions_are_not_split(project, text, hint):
    _m, client, figs, _state = project
    (figs / "data").mkdir(exist_ok=True)
    (figs / "data" / "t.csv").write_text(text, encoding="utf-8")
    out = propose(client, render="lazy", understand=False, hint=hint).get_json()
    assert "trend_facets" not in [i["title_code"] for i in out.get("items") or []]
