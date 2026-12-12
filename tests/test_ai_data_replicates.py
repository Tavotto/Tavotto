# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""宽表里的重复测量列（`Control_1..3`、`rep1..3`）合并成均值 ± 标准差（ADR 0178 修订 2026-12-11，维护者准许看列名）。

判据的主语：**认成几个条件**（`replicate_columns`）与**推荐那张图实际画的东西**。认错比不认更糟：拿不准一律照旧逐列画。
"""

from __future__ import annotations

import math

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as R
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401

TIMES = (0, 5, 10, 15, 20, 30)


def csv(cols, x="time_min", xs=TIMES, scale=lambda c: 1.0):
    head = ([x] if x else []) + list(cols)
    rows = [
        ([str(t)] if x else [])
        + [f"{scale(c) * (90 - t + 3 * (j % 3) + k % 2):g}" for j, c in enumerate(cols)]
        for k, t in enumerate(xs)
    ]
    return "\n".join(",".join(r) for r in [head, *rows]) + "\n"


def groups_of(tmp_path, text):
    p = tmp_path / "t.csv"
    p.write_text(text, encoding="utf-8")
    found = R.replicate_columns(adf.inspect_data_source(p, None, v2=True))
    if found is None:
        return None
    out: dict[str, list[str]] = {}
    for col, label in found[1]:
        out.setdefault(label, []).append(col)
    return out


TWO = ["Control_1", "Control_2", "Control_3", "Drug_1", "Drug_2", "Drug_3"]


@pytest.mark.parametrize(
    "cols",
    [
        TWO,
        [c.replace("_", "-") for c in TWO],
        [c.replace("_", " ") for c in TWO],
        [c.replace("_", " #") for c in TWO],
        [c.replace("_", " (") + ")" for c in TWO],
        [c.replace("_", "_rep") for c in TWO],
        [c.replace("_", " R") for c in TWO],
        [
            "Control",
            "Control.1",
            "Control.2",
            "Drug",
            "Drug.1",
            "Drug.2",
        ],  # pandas 给重名列改的名字
    ],
    ids=["_", "-", "space", "#", "paren", "rep", "R", "pandas"],
)
def test_numbered_columns_are_replicates_of_one_condition(tmp_path, cols):
    got = groups_of(tmp_path, csv(cols))
    assert got == {"Control": cols[:3], "Drug": cols[3:]}


@pytest.mark.parametrize(
    "cols", [["rep1", "rep2", "rep3"], ["R1", "R2"], ["重复1", "重复2", "重复3"]]
)
def test_bare_replicate_names_are_one_condition(tmp_path, cols):
    got = groups_of(tmp_path, csv(cols))
    assert got is not None and list(got.values()) == [cols]


@pytest.mark.parametrize(
    "cols",
    [
        ["sample_1", "sample_2", "sample_3"],  # 更可能是三个样品
        ["s1", "s2", "s3"],
        ["Control_1", "Drug_1"],  # 每个条件只有一列
        ["Control_1", "Control_3", "Drug_1", "Drug_3"],  # 序号不连续
        ["Control_2", "Control_3", "Drug_2", "Drug_3"],  # 不从 1 起
        ["Control_1", "Control_2", "Blank"],  # 混着别的列
        ["strain_1", "stress_1", "strain_2", "stress_2"],  # 成对的坐标
        ["x_1", "x_2", "y_1", "y_2"],
        ["load_1", "load_2", "stress_MPa_1", "stress_MPa_2"],  # 有的有单位、有的没有
        ["Au_10nm", "Au_40nm", "Au_80nm"],
        ["PM10", "PM25"],
    ],
)
def test_anything_unclear_is_left_alone(tmp_path, cols):
    assert groups_of(tmp_path, csv(cols)) is None


def test_columns_on_different_scales_are_not_replicates(tmp_path):
    text = csv(TWO, scale=lambda c: 100.0 if c == "Control_2" else 1.0)
    assert groups_of(tmp_path, text) is None


def draw(project, text, hint=None, **answers):
    _m, client, figs, _state = project
    (figs / "data").mkdir(exist_ok=True)
    (figs / "data" / "t.csv").write_text(text, encoding="utf-8")
    body = {"render": "lazy", "understand": False, "answers": answers}
    out = propose(client, **({**body, "hint": hint} if hint else body)).get_json()
    assert out["kind"] == "candidates", out
    return out


def test_two_conditions_are_two_mean_lines_with_a_band(project):
    _m, client, figs, _state = project
    out = draw(project, csv(TWO))
    top = out["items"][0]
    assert top["recommended"] and top["title_code"] == "line_band" and top["error"] == "sd"
    assert top["values"]["x"] == "time_min" and top["values"]["y"] == TWO
    assert top["facts"]["groups"] == 2 and top["facts"]["drawn"] == 6 * len(TIMES)
    assert out["roles"]["replicates"] == {"groups": [["Control", TWO[:3]], ["Drug", TWO[3:]]]}
    assert out["roles"]["y"] == TWO and "stack" not in out["roles"]
    assert out["roles"]["options"]["x"] == ["time_min", *TWO]  # 横轴只列一次
    assert client.get(top["thumbnail_url"]).status_code == 200
    done = commit(client, out["session"], top["id"])
    assert done.status_code == 200 and done.get_json()["data_check"] == "verified", done.get_json()
    (script,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    text = script.read_text(encoding="utf-8")
    assert "apply_stack(header, rows, STACK, *STACK_NAMES, STACK_X, STACK_LABELS)" in text


def test_one_condition_is_one_mean_line_on_a_log_dose_axis(project):
    doses = draw(project, csv(["rep1", "rep2", "rep3"], x="dose", xs=(0.01, 0.1, 1, 10, 100)))
    assert doses["items"][0]["title_code"] == "line_band" and "replicates" in doses["roles"]
    assert doses["items"][0]["values"]["scale"] == "log_x" and doses["roles"]["x_scale"] == "log"
    linear = draw(
        project,
        csv(["rep1", "rep2", "rep3"], x="dose", xs=(0.01, 0.1, 1, 10, 100)),
        x_scale="linear",
    )
    assert "scale" not in linear["items"][0]["values"]


def test_without_an_axis_the_conditions_are_compared(project):
    out = draw(project, csv(TWO, x=None))
    assert out["items"][0]["title_code"] == "points_mean" and out["roles"]["x"] is None
    assert "replicates" in out["roles"]


def test_a_row_without_an_x_value_is_reported_once(project):
    out = draw(project, csv(TWO) + ",1,2,3,4,5,6\n")
    assert out["items"][0]["unplotted"]["count"] == 1


@pytest.mark.parametrize(
    "answers", [{"replicates": "off"}, {"y": ["Control_1", "Drug_1"]}, {"y": "Drug_2"}]
)
def test_the_user_can_draw_the_columns_one_by_one(project, answers):
    out = draw(project, csv(TWO), **answers)
    assert "replicates" not in out["roles"]
    assert all("replicates" not in i["values"] for i in out["items"])


@pytest.mark.parametrize(
    ("hint", "labels"),
    [
        ("mean and SD over time_min", ["Control", "Drug"]),
        ("plot Drug_1, Drug_2 and Drug_3 over time_min", ["Drug"]),
        ("plot Control_1 and Control_2 over time_min", None),
    ],
)
def test_a_sentence_picks_whole_conditions_or_columns(project, hint, labels):
    out = draw(project, csv(TWO), hint=hint)
    got = out["roles"].get("replicates")
    assert (got and [g[0] for g in got["groups"]]) == labels


def test_the_model_does_not_split_them_again(project, tmp_path):
    """读懂数据把每一列都判成测量值：不该因此拆回一列一条线。"""
    from tavotto.engine import ai_data_roles as roles

    p = tmp_path / "t.csv"
    p.write_text(csv(TWO), encoding="utf-8")
    (entry,) = adf.profile_folder(tmp_path).tables
    shape = {
        "columns": [{"name": "time_min", "role": "time"}]
        + [{"name": c, "role": "measure"} for c in TWO],
        "picks": {"x": "time_min", "y": TWO, "group": "none"},
    }
    got = roles.interpret(entry, adf.inspect_data_source(p, None, v2=True), shape, None)
    assert got.picks == {}


def test_a_position_where_every_replicate_is_missing_breaks_the_line():
    """某个条件在中间一个横轴位置上几次重复全空：长表留一行空值，折线 / 误差带在那里断开，不把两侧直接连起来（Codex #2799）。"""
    header = ["time_min", *TWO]
    rows = [
        ["0", "1", "2", "3", "4", "5", "6"],
        ["5", "", "", "", "4", "5", "6"],
        ["10", "1", "2", "3", "4", "5", "6"],
    ]
    labels = ["Control"] * 3 + ["Drug"] * 3
    head, long = adf.apply_stack(header, rows, TWO, "value", "group", "time_min", labels)
    assert head == ["time_min", "value", "group"]
    assert ["5", "", "Control"] in long and len(long) == 3 * 3 + 3 * 2 + 1
    from tavotto.engine import ai_data_template as T

    xs, vals = T.trend_data(head, long, "time_min", ["value"], "group", None, None, False)[
        "series"
    ][("", "Control", "value", "")]
    assert xs[3] == 5.0 and math.isnan(vals[3])  # 0 处三个值之后，5 处是一个空值


def test_the_units_row_reaches_the_axis_title_of_the_merged_values(project):
    """单位行写了 MPa：合并后的纵轴是合成的值列，标题仍带共同单位（Codex #2799）。"""
    _m, client, figs, _state = project
    text = csv(TWO)
    head, rest = text.split("\n", 1)
    out = draw(project, head + "\nmin," + ",".join(["MPa"] * len(TWO)) + "\n" + rest)
    top = out["items"][0]
    assert top["title_code"] == "line_band" and "replicates" in out["roles"]
    assert commit(client, out["session"], top["id"]).status_code == 200
    (script,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    assert "(MPa)" in next(
        line
        for line in script.read_text(encoding="utf-8").splitlines()
        if line.startswith("YLABEL")
    )
