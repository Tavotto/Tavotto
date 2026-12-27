"""同一批对象在两个条件下各测一次、又分了组的表：横轴是条件、颜色是组别；名字多的排序图带上现成的误差线（ADR 0178 修订 2026-12-24）。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_conventions as C, ai_data_figure as adf
from tests.test_ai_data_first_choice import _items
from tests.test_ai_data_named_rows import SPECIES, _mess


# --------------------------------------------------------------------------- 两个条件的名字证据
@pytest.mark.parametrize(
    ("cols", "want"),
    [
        (("Movement (cm) · CD", "Movement (cm) · TD"), (("CD", "TD"), "Movement (cm)")),
        (("score_pre", "score_post"), (("pre", "post"), "score")),
        (("before weight", "after weight"), (("before", "after"), "weight")),
        (("Day 1", "Day 8"), (("Day 1", "Day 8"), "")),
        (("评分 前", "评分 后"), (("前", "后"), "评分")),
    ],
)
def test_two_conditions_of_one_quantity(cols, want):
    assert C.two_conditions(cols) == want


@pytest.mark.parametrize(
    "cols",
    [
        ("height", "weight"),
        ("score_A", "score_B"),  # 两个分量表，不是先后
        ("leaf length", "leaf width"),
        ("Plot · Height", "Plot · Mass"),  # 上一层不是带单位的量
        ("Movement (cm) · 1", "Movement (cm) · 2"),  # 重复编号
        ("Movement (cm) · mean", "Movement (cm) · sd"),
        ("Soil (0-10 cm) · Density (g/cm3)", "Soil (0-10 cm) · Water (%)"),
        ("Day 1", "Week 8"),
        ("pre", "pre"),
    ],
)
def test_other_pairs_of_columns_are_not_two_conditions(cols):
    assert C.two_conditions(cols) is None


# --------------------------------------------------------------------------- 首选图
HEAD = ["Subject ID", "Treatment", "score_pre", "score_post"]


def _rows(second=(12, 30)):
    pre, post = _mess(12, 10, 25, 1), _mess(12, *second, 2)
    return [
        [f"TR{40 + 3 * i}", "Drug" if i % 2 else "Vehicle", a, b]
        for i, (a, b) in enumerate(zip(pre, post))
    ]


def test_condition_on_the_axis_and_group_as_colour(tmp_path):
    items = _items(tmp_path, HEAD, _rows())
    top = items[0]["values"]
    assert items[0]["title_code"] == "points_mean"
    assert (top["x"], top["y"], top["group"]) == (None, HEAD[2:], "Treatment")
    assert "replicates" not in top
    codes = [i["title_code"] for i in items]
    assert not any(c.startswith("line") for c in codes) and any("scatter" in c for c in codes)
    assert items[0]["coverage"]["raw_checked"]
    assert items[0]["facts"]["drawn"] == 24 and items[0]["facts"]["groups"] == 4


def test_no_line_joins_the_two_conditions(tmp_path):
    """是不是配对由用户说；规则不替用户连线。"""
    assert "paired_lines" not in [i["title_code"] for i in _items(tmp_path, HEAD, _rows())]


def test_a_row_without_a_group_is_left_out(tmp_path):
    rows = _rows()
    rows[3][1] = ""
    items = _items(tmp_path, HEAD, rows)
    assert items[0]["title_code"] == "points_mean" and items[0]["facts"]["drawn"] == 22
    # 没画的那一行要数出来，不能报成「22 个全画了」
    assert items[0]["unplotted"]["count"] == 1
    assert (items[0]["facts"]["rows"], items[0]["facts"]["skipped_missing"]) == (24, 1)


@pytest.mark.parametrize(
    ("header", "units", "label"),
    [
        (["distance_pre", "distance_post"], ["cm", "cm"], "distance (cm)"),
        (["distance_pre", "distance_post"], ["cm", "mm"], "distance"),
        (["Movement (cm) · CD", "Movement (cm) · TD"], ["cm", "cm"], "Movement (cm)"),
    ],
)
def test_the_shared_axis_label_keeps_the_unit_row(header, units, label):
    from types import SimpleNamespace

    from tavotto.engine import ai_data_template as T

    summary = SimpleNamespace(
        col_units=dict(zip(header, units)),
        per_column={c: SimpleNamespace(numeric=3, percent_numeric=0) for c in header},
    )
    recipe = SimpleNamespace(
        stack_xs=(), stack_err=(), stack_factors=("a", "b"), stack_x="g", stack=tuple(header)
    )
    assert T._value_label(recipe, summary) == label


@pytest.mark.parametrize(
    ("header", "rows"),
    [
        (["Subject ID", "Treatment", "height", "weight"], _rows()),
        (HEAD, _rows(second=(2000, 3000))),  # 量级差得太多，不是同一个量
        (["Subject ID", "Treatment", "score_pre", "score_pre_sd"], _rows((1, 3))),
    ],
)
def test_other_tables_keep_their_reading(tmp_path, header, rows):
    top = _items(tmp_path, header, rows)[0]["values"]
    assert top["y"] != header[2:]


def test_apply_stack_can_take_the_group_from_a_column():
    rows = [["a", "1", "2"], ["b", "3", ""], ["", "5", "6"]]
    got = adf.apply_stack(
        ["g", "p", "q"],
        rows,
        ["p", "q"],
        "value",
        "group",
        "g",
        ["p", "q"],
        "condition",
        factors=["before", "after"],
    )
    assert got == (
        ["condition", "value", "group"],
        [["before", "1", "a"], ["before", "3", "b"], ["after", "2", "a"]],
    )


# --------------------------------------------------------------------------- 排序图的误差线
def _ranked(tmp_path, lo=5, hi=9, err=(0.1, 0.4), extra=()):
    names = [f"{a}{b}" for a in SPECIES for b in ("ella", "ossa", "ina", "ula")]
    cols = [_mess(40, lo, hi, 2), _mess(40, *err, 3), *[_mess(40, 0.1, 0.4, 7) for _ in extra]]
    rows = [list(r) for r in zip(names, *cols)]
    return _items(tmp_path, ["species", "height", "height se", *extra], rows)[0]


def test_many_names_are_ranked_with_their_error_bars(tmp_path):
    top = _ranked(tmp_path)
    assert top["title_code"] == "ranking_dots"
    assert (top["error"], top["error_column"], top["error_source"]) == (
        "sem",
        "height se",
        "column",
    )
    assert [layer["mark"] for layer in top["coverage"]["layers"]] == ["points", "errorbar"]


def test_two_error_columns_or_a_negative_error_draw_no_error_bars(tmp_path):
    assert "error" not in _ranked(tmp_path, extra=("height sd",))
    assert "error" not in _ranked(tmp_path, err=(-0.4, 0.4))


def test_the_error_bars_lie_along_the_value_axis(tmp_path):
    """横向的图上误差沿横轴画：脚本里是 `xerr`，竖向的图照旧是 `yerr`。"""
    from tavotto.engine import ai_data_recipe as R, ai_data_template as T

    names = [f"{a}{b}" for a in SPECIES for b in ("ella", "ossa", "ina", "ula")]
    p = tmp_path / "t.csv"
    lines = [f"{n},{y},{e}" for n, y, e in zip(names, _mess(40, 5, 9), _mess(40, 0.1, 0.4, 3))]
    p.write_text("\n".join(["species,height,height se", *lines]) + "\n", encoding="utf-8")
    s = adf.inspect_data_source(p, None, v2=True)
    entry = adf.TableEntry("t.csv", None, False, s)
    res = R.default_candidates(
        adf.FolderProfile((entry,), (), False, None),
        table="t.csv",
        confirmed=R.Confirmed(),
        values=s,
    )
    top = res.items[0].recipe
    assert (top.orient, top.err) == ("h", "height se")
    assert R.FigureRecipe.from_dict(top.to_dict()) == top
    script = T.render_recipe_script(entry, top, data_rel="t.csv", stem="t").script
    assert "centers, pos, xerr=errs" in script and "yerr=" not in script


def test_single_treatments_and_mixtures_are_separate_groups(tmp_path):
    cols = ["DrugA-1", "DrugA-2", "DrugB", "DrugC", "DrugA + DrugB", "DrugA + DrugC"]
    rows = [[i + 1, *[(i + j) % 7 for j in range(len(cols))]] for i in range(7)]
    top = _items(tmp_path, ["Replicates", *cols], rows)[0]
    assert top["values"]["family"] == "comparison"
    assert top["values"]["y"] == cols


@pytest.mark.parametrize("extra", ["Time", "A + D", "A + A", "20", "mean", "A + "])
def test_combination_evidence_must_cover_every_column(extra):
    assert not C.all_conditions(["A", "B", "C", "A + B", "B + C", extra])


def test_each_numbered_load_is_a_condition_not_a_replicate(tmp_path):
    rows = [[name, group, a, b, a + b] for name, group, a, b in _rows()]
    levels = ["load1", "load2", "load3"]
    items = _items(tmp_path, ["Subject", "Cohort", *levels], rows)
    v = items[0]["values"]
    assert (v["family"], v["y"], v["group"]) == ("comparison", levels, "Cohort")
    assert items[0]["facts"]["drawn"] == 36 and items[0]["facts"]["groups"] == 6
    assert not any(i["title_code"] == "paired_lines" for i in items)


@pytest.mark.parametrize(
    "cols",
    [
        ("load1", "load1", "load3"),
        ("visit1", "load2", "visit3"),
        ("Replicate1", "Replicate2", "Replicate3"),
        ("load2", "load1", "load3"),
    ],
)
def test_numbering_alone_does_not_make_a_series_of_conditions(cols):
    assert C.condition_levels(cols) is None


def _scores():
    return [[i + 1, (i % 2) + 1, 30 + i, 36 + i % 4, 6 + i % 4 - i, i * 0.8] for i in range(22)]


SCORES = ["序号", "组别", "前量表得分", "后量表得分", "△量表得分", "其他指标"]


def test_a_checked_change_column_identifies_the_visits_with_a_coded_group(tmp_path):
    top = _items(tmp_path, SCORES, _scores())[0]
    v = top["values"]
    assert top["title_code"] == "box_points"
    assert (v["family"], v["y"], v["group"]) == ("comparison", SCORES[2:4], "组别")
    assert top["facts"]["drawn"] == 44 and top["facts"]["groups"] == 4
    assert v["x"] is None


@pytest.mark.parametrize("bad", ["value", "label", "missing", "group"])
def test_inconsistent_or_unlabelled_change_is_not_visit_evidence(tmp_path, bad):
    head, rows = SCORES.copy(), _scores()
    if bad == "value":
        rows[7][4] += 1
    elif bad == "label":
        head[4] = "△另一量表"
    elif bad == "missing":
        rows[2][4] = ""
    else:
        head[1] = "年份"
    v = _items(tmp_path, head, rows)[0]["values"]
    assert v["y"] != SCORES[2:4]


def test_user_named_response_wins_over_a_consistent_change(tmp_path):
    v = _items(tmp_path, SCORES, _scores(), hint="比较其他指标")[0]["values"]
    assert v["y"] == ["其他指标"]
