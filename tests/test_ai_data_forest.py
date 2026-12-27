# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""森林图（ADR 0178 修订 2026-12-23）：列名写明是置信区间才认；估计值与上下限逐点核对；长得像的表照旧。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_conventions as C, ai_data_figure as adf, ai_data_recipe as recipe
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401


@pytest.mark.parametrize(
    ("nums", "want"),
    [
        (["Estimate", "CI Low", "CI High"], ("Estimate", "CI Low", "CI High")),
        (["OR", "LCL", "UCL", "Weight"], ("OR", "LCL", "UCL")),
        (["效应量", "95%置信下限", "95%置信上限"], ("效应量", "95%置信下限", "95%置信上限")),
        (["hazard_ratio", "ci_lower", "ci_upper", "p"], ("hazard_ratio", "ci_lower", "ci_upper")),
        (["Estimate", "Lower", "Upper"], None),  # 没写是什么区间
        (["Difference", "Lower LoA", "Upper LoA"], None),  # 一致性界限，不是置信区间
        (["Mean", "CI Low", "CI High"], None),  # 一组测量的均值：不是效应量
        (["OR", "HR", "CI Low", "CI High"], None),  # 两个估计值，分不清区间是谁的
        (["Estimate", "CI Low"], None),
        (["Precision", "Social lower", "Decision upper"], None),  # 单词里的 ci 不算
    ],
)
def test_interval_names(nums, want):
    assert C.interval_names(nums) == want


@pytest.mark.parametrize(
    ("est", "lows", "want"),
    [
        ("Odds ratio", [0.4, 0.8], "null_one"),
        ("HR", [0.4, 0.8], "null_one"),
        ("OR", [-0.4, 0.8], None),  # 比值不会是负的：多半取过对数却没写，不画
        ("log odds ratio", [-0.4, 0.8], "null_zero"),
        ("Mean difference", [-0.4], "null_zero"),
        ("Estimate", [0.1], None),
        ("Error", [0.1], None),
    ],
)
def test_where_no_effect_is(est, lows, want):
    assert C.null_value(est, lows) == want


def test_the_tables_own_reference_column():
    assert C.null_column("Reference", [0.0, 0.0], [-1.0]) == "null_zero"
    assert C.null_column("ref_value", [1.0, 1.0], [0.2]) == "null_one"
    assert C.null_column("Reference", [1.0, 1.0], [-0.2]) is None
    assert C.null_column("Reference", [0.0, 1.0], [0.2]) is None
    assert C.null_column("Preference", [0.0, 0.0], [0.2]) is None


ROWS = [
    ("Smith 2010", 0.62, 0.41, 0.94),
    ("Lee 2012", 1.35, 0.88, 2.07),
    ("Garcia 2015", 0.48, 0.25, 0.92),
    ("Pooled", 0.78, 0.65, 0.94),
]


def ask(client, figs, header, rows, **kw):
    (figs / "data").mkdir(exist_ok=True)
    text = "\n".join([",".join(header), *(",".join(map(str, r)) for r in rows)]) + "\n"
    (figs / "data" / "t.csv").write_text(text, encoding="utf-8")
    return propose(client, table="t.csv", render="lazy", understand=False, **kw).get_json()


def codes(out):
    return [i["title_code"] for i in out.get("items") or []]


def test_a_forest_plot_comes_first_and_every_bound_is_verified(project):
    _m, client, figs, _s = project
    out = ask(client, figs, ["Study", "Odds ratio", "CI Low", "CI High"], ROWS)
    assert codes(out)[0] == "forest" and "heatmap" not in codes(out)
    assert out["roles"]["x"] == "Study" and out["roles"]["y"] == ["Odds ratio"]
    done = commit(client, out["session"], out["items"][0]["id"]).get_json()
    assert done["data_check"] == "verified", done
    (path,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    script = path.read_text("utf-8")
    assert "axvline(1" in script and "set_xscale('log')" in script


def test_an_estimate_without_a_known_null_gets_no_reference_line(project):
    _m, client, figs, _s = project
    out = ask(client, figs, ["Study", "Estimate", "CI Low", "CI High"], ROWS)
    done = commit(client, out["session"], out["items"][0]["id"]).get_json()
    assert done["data_check"] == "verified", done
    (path,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    assert "axvline" not in path.read_text("utf-8")


@pytest.mark.parametrize(
    "rows",
    [
        [*ROWS[:3], ("Pooled", 0.98, 0.65, 0.94)],  # 估计值在区间外
        [*ROWS[:3], ("Smith 2010", 0.78, 0.65, 0.94)],  # 名字重复
        [*ROWS[:3], ("Pooled", 0.78, "", 0.94)],  # 缺下限
    ],
)
def test_a_table_that_does_not_hold_together_is_left_alone(project, rows):
    _m, client, figs, _s = project
    assert "forest" not in codes(
        ask(client, figs, ["Study", "Odds ratio", "CI Low", "CI High"], rows)
    )


def test_picking_another_column_puts_the_forest_plot_away(project):
    _m, client, figs, _s = project
    rows = [(*r, w) for r, w in zip(ROWS, (12, 9, 6, 49))]
    header = ["Study", "Odds ratio", "CI Low", "CI High", "Weight"]
    assert codes(ask(client, figs, header, rows))[0] == "forest"
    out = ask(client, figs, header, rows, answers={"y": "Weight"})
    assert "forest" not in codes(out)
    out = ask(client, figs, header, rows, answers={"x": "Study", "y": "Odds ratio"})
    assert codes(out)[0] == "forest"


@pytest.mark.parametrize(
    ("hint", "forest"),
    [
        ("Plot Weight on the y axis and Odds ratio on the x axis", False),
        ("plot Weight for each study", False),
        ("forest plot with Odds ratio on the x axis", True),
        ("show Odds ratio with CI Low and CI High", True),
        ("forest plot using CI Low and CI High", True),
    ],
)
def test_columns_named_in_the_request_are_honoured(project, hint, forest):
    """话里点名的列与右栏选的列同样算数（M-27）：点了森林图画不到的列，就不拿森林图顶掉。"""
    _m, client, figs, _s = project
    rows = [(*r, w) for r, w in zip(ROWS, (12, 9, 6, 49))]
    out = ask(client, figs, ["Study", "Odds ratio", "CI Low", "CI High", "Weight"], rows, hint=hint)
    assert (codes(out)[0] == "forest") is forest, out


@pytest.mark.parametrize("name", ["Cohen’s d", "Cohen's d", "Hedges g", "Glass’s delta"])
def test_standardized_differences_have_zero_null(name):
    cols = [name, "95% CI lower", "95% CI upper"]
    assert C.interval_names(cols) == tuple(cols)
    assert C.null_value(name, [-0.1]) == "null_zero"


@pytest.mark.parametrize(
    "lo,hi",
    [
        ("90% CI lower", "95% CI upper"),
        ("lower confidence limit", "upper credible limit"),
        ("CI low 99%", "CI high 95%"),
    ],
)
def test_incompatible_limits_are_not_one_interval(lo, hi):
    assert C.interval_names(["Estimate", lo, hi]) is None


def test_standardized_difference_commits_all_bounds(project):
    _m, client, figs, _s = project
    out = ask(
        client,
        figs,
        ["Study", "Cohen's d", "95% CI Low", "95% CI High"],
        [("Study A", -0.4, -0.8, 0.1), *ROWS],
    )
    assert codes(out)[0] == "forest"
    done = commit(client, out["session"], out["items"][0]["id"]).get_json()
    assert done["data_check"] == "verified"


_EFFECTS = [
    ("pain", -4.1, -0.5, -6.0, -2.2),
    ("sleep", 2.0, 0.3, 0.5, 3.5),
    ("mood", 5.5, 0.8, 3.1, 7.9),
]


@pytest.mark.parametrize(
    "head,order",
    [
        (["Outcome", "Mean difference", "Cohen's d", "95% CI lower", "95% CI upper"], range(5)),
        (["outcome", "ESTIMATE", "cohen's D", "95% ci Lower", "95% ci Upper"], range(5)),
        (["结局", "效应估计值", "Cohen's d", "95% 置信下限", "95% 置信上限"], range(5)),
        (["Outcome", "Odds ratio", "Hedges' g", "CI low", "CI high"], (0, 2, 4, 1, 3)),
    ],
)
def test_the_plain_estimate_keeps_its_interval_beside_a_standardized_one(head, order):
    names = [head[i] for i in order if i]
    assert C.interval_names(names) == (head[1], head[3], head[4])


def test_two_standardized_effects_and_one_interval_are_not_guessed():
    assert C.interval_names(["Cohen's d", "Hedges' g", "CI low", "CI high"]) is None


def test_an_unnamed_column_inside_the_interval_leaves_the_owner_open(tmp_path):
    head = ["Study", "Mean change", "Cohen's d", "95% CI lower", "95% CI upper"]
    rows = [["A", 0.6, 0.5, 0.2, 0.8], ["B", -0.1, -0.2, -0.6, 0.2], ["C", 1.0, 0.9, 0.4, 1.4]]
    path = tmp_path / "t.csv"
    path.write_text("\n".join(",".join(map(str, r)) for r in [head, *rows]), encoding="utf-8")
    assert recipe.interval_columns(adf.inspect_data_source(path, v2=True)) is None


def test_picking_the_plain_estimate_keeps_its_interval(tmp_path):
    head = ["Outcome", "Mean difference", "Cohen's d", "95% CI lower", "95% CI upper"]
    rows = [head, *_EFFECTS]
    path = tmp_path / "t.csv"
    path.write_text("\n".join(",".join(map(str, r)) for r in rows), encoding="utf-8")
    top = _proposed_items(tmp_path, answers={"x": "Outcome", "y": "Mean difference"})[0]
    assert top["title_code"] == "forest"
    assert top["values"]["y"] == ["Mean difference", "95% CI lower", "95% CI upper"]


@pytest.mark.parametrize(
    "names,expected",
    [
        (
            ["Cohen’s d estimate", "Cohen’s d 95% CI low", "Cohen’s d 95% CI high"],
            "Cohen’s d estimate",
        ),
        (["效应 估计值", "效应 95% 置信下限", "效应 95% 置信上限"], "效应 估计值"),
        (
            ["Mean difference", "Cohen's d", "Cohen's d 95% CI lower", "Cohen's d 95% CI upper"],
            "Cohen's d",
        ),
        (["OR", "HR", "95% CI lower of HR", "95% CI upper of HR"], "HR"),
        (
            ["均值差值", "效应估计值", "效应估计值 95%置信下限", "效应估计值 95%置信上限"],
            "效应估计值",
        ),
        (["Difference (mm)", "95% CI lower (mm)", "95% CI upper (mm)"], "Difference (mm)"),
        (["Estimate", "lower_95_CI", "upper_95_CI"], "Estimate"),
        (["Mean difference", "Cohen's d 95% CI lower", "Cohen's d 95% CI upper"], None),
        (["Mean difference", "Cohen's d", "Cohen's d 95% CI lower", "95% CI upper"], None),
        (["Cohen's d", "OR", "Cohen's d 95% CI lower", "OR 95% CI upper"], None),
        (["Mean difference", "Hedges' g CI lower", "Hedges' g CI upper"], None),
        (["Estimate", "log OR 95% CI lower", "log OR 95% CI upper"], None),
    ],
)
def test_an_interval_that_names_its_owner_is_paired_only_with_it(names, expected):
    found = C.interval_names(names)
    assert (found and found[0]) == expected


_OWNED = [
    "Outcome",
    "Mean difference",
    "Cohen's d",
    "Cohen's d 95% CI lower",
    "Cohen's d 95% CI upper",
]


@pytest.mark.parametrize("answers,owner", [({}, "Cohen's d"), ({"y": "Mean difference"}, None)])
def test_the_forest_uses_the_named_owner_or_stays_apart(tmp_path, answers, owner):
    rows = [["A", 0.6, 0.5, 0.2, 0.8], ["B", -0.1, -0.2, -0.6, 0.2], ["C", 1.0, 0.9, 0.4, 1.4]]
    (tmp_path / "t.csv").write_text(
        "\n".join(",".join(map(str, r)) for r in [_OWNED, *rows]), encoding="utf-8"
    )
    top = _proposed_items(tmp_path, answers=answers)[0]
    if owner:
        assert top["title_code"] == "forest" and top["values"]["y"][0] == owner
    else:
        assert top["title_code"] != "forest"
