# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""右栏「数据排布」：用户点选「每列是一组」/「每两列是一组 x / y」后照它画（外部评审 2026-12-11 P7，ADR 0178 修订 2026-12-13）。

判据的主语：点选后推荐的画法、画进 PDF 的线与点、没画的点的计数；**没点就逐字照旧**（只加选项，不自动改）。
"""

from __future__ import annotations

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as R
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401

XY = (
    "strain_1,stress_MPa_1,strain_2,stress_MPa_2,strain_3,stress_MPa_3\n"
    "0.0,-0.6,0.0,0.2,0.0,-1.3\n"
    "0.002,5.3,0.003,6.0,0.003,5.4\n"
    "0.005,8.8,0.005,11.9,0.006,10.2\n"
    "0.007,14.1,0.008,16.6,0.009,15.9\n"
    "0.009,18.0,0.010,20.1,,\n"
    "0.011,21.5,,22.0,,\n"
)
GROUPS = (
    "Vehicle,Low dose,High dose\n"
    "12.1,10.2,7.9\n11.8,9.7,8.4\n12.6,10.9,7.1\n13.0,9.9,8.8\n12.2,10.4,7.6\n"
)


def run(project, text, **answers):
    _m, client, figs, _state = project
    (figs / "data").mkdir(exist_ok=True)
    (figs / "data" / "t.csv").write_text(text, encoding="utf-8")
    out = propose(client, render="lazy", understand=False, answers=answers).get_json()
    assert out["kind"] == "candidates", out
    return out


def codes(out):
    return [i["title_code"] for i in out["items"]]


def test_without_a_pick_nothing_changes_and_the_options_are_offered(project):
    out = run(project, XY)
    assert out["roles"]["wide_options"] == ["groups", "xy_pairs"]
    assert "wide" not in out["roles"]
    assert codes(out) == codes(run(project, XY, wide="bogus"))


def test_xy_pairs_draw_one_line_per_pair_and_verify(project):
    _m, client, figs, _state = project
    out = run(project, XY, wide="xy_pairs")
    assert out["roles"]["wide"] == "xy_pairs"
    assert out["roles"]["pairs"] == [
        ["strain_1", "stress_MPa_1"],
        ["strain_2", "stress_MPa_2"],
        ["strain_3", "stress_MPa_3"],
    ]
    assert codes(out)[0] == "line_points", codes(out)
    first = out["items"][0]
    assert first["facts"]["groups"] == 3
    # 第 7 行第 2 对：纵轴有数、横轴空着 → 画不到坐标里，如实报
    assert first["unplotted"]["count"] == 1, first["unplotted"]
    thumb = client.get(first["thumbnail_url"])
    assert thumb.status_code == 200, thumb.get_data(as_text=True)[:300]
    done = commit(client, out["session"], first["id"])
    assert done.status_code == 200 and done.get_json()["data_check"] == "verified", done.get_json()
    (script,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    text = script.read_text(encoding="utf-8")
    assert "STACK_XS = ['strain_1', 'strain_2', 'strain_3']" in text
    assert "STACK_X_NAME = 'strain'" in text
    assert "YLABEL = 'stress (MPa)'" in text  # 不是合成的 `value`


def test_each_column_is_a_group(project):
    # 第一列叫横轴的名字：只多一张备选，不自动改
    plain = run(project, GROUPS.replace("Vehicle", "Time"))
    assert plain["roles"]["wide_options"] == ["groups"]
    assert codes(plain)[0] != "points_mean" and "wide" not in plain["roles"]
    # 名字看不出横轴（维护者 2026-12-25 改判，此前只作备选）：按组比较
    unnamed = run(project, GROUPS.replace("Vehicle", "Batch"))
    assert codes(unnamed)[0] == "points_mean" and unnamed["roles"]["wide"] == "groups"
    # 第一列的名字说的就是一个组（ADR 0178 修订 2026-12-23）：直接按「每列是一组」画，右栏照实显示
    named = run(project, GROUPS)
    assert codes(named)[0] == "points_mean" and named["roles"]["wide"] == "groups"
    picked = run(project, GROUPS, wide="groups")
    assert picked["roles"]["wide"] == "groups"
    assert picked["roles"]["stack"] is True
    assert codes(picked)[0] in ("points_mean", "box_points"), codes(picked)


def test_xy_pairs_not_offered_for_an_odd_or_mixed_table(project):
    out = run(project, GROUPS, wide="xy_pairs")  # 三列：凑不成对 → 当没点
    assert "wide" not in out["roles"]
    assert "xy_pairs" not in out["roles"]["wide_options"]
    mixed = "name,a,b,c\nx,1,2,3\ny,2,3,4\nz,3,4,5\n"
    assert "wide_options" not in run(project, mixed)["roles"]


def test_apply_stack_pairs_drop_points_without_an_x():
    header = XY.splitlines()[0].split(",")
    rows = [r.split(",") for r in XY.strip().splitlines()[1:]]
    h, long = adf.apply_stack(
        header,
        rows,
        ["stress_MPa_1", "stress_MPa_2", "stress_MPa_3"],
        R.STACK_VALUE,
        R.STACK_CAT,
        ["strain_1", "strain_2", "strain_3"],
        ["stress_MPa_1", "stress_MPa_2", "stress_MPa_3"],
        "strain",
    )
    assert h == ["strain", R.STACK_VALUE, R.STACK_CAT]
    per = {
        g: [r for r in long if r[2] == g] for g in ("stress_MPa_1", "stress_MPa_2", "stress_MPa_3")
    }
    assert [len(v) for v in per.values()] == [6, 5, 4]
    assert per["stress_MPa_1"][-1] == ["0.011", "21.5", "stress_MPa_1"]


def test_stack_x_name():
    assert R.stack_x_name(["strain_1", "strain_2"]) == "strain"
    assert R.stack_x_name(["time", "t"]) == "x"


def test_xy_pairs_keep_the_units_row(project):
    """单位写在表头下一行（`s,N,s,N`）：合成的横轴与值轴标题都带上共同单位（Codex #2843）。"""
    _m, client, figs, _state = project
    text = "time_1,load_1,time_2,load_2\ns,N,s,N\n" + "".join(
        f"{i},{i * 2 + 1},{i + 0.5},{i * 3}\n" for i in range(8)
    )
    out = run(project, text, wide="xy_pairs")
    assert out["roles"]["wide"] == "xy_pairs"
    first = out["items"][0]
    done = commit(client, out["session"], first["id"])
    assert done.status_code == 200, done.get_json()
    (script,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    body = script.read_text(encoding="utf-8")
    assert "XLABEL = 'time (s)'" in body and "YLABEL = 'load (N)'" in body
