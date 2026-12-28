"""统计报告中的名字、分组字母和统计量。默认点的位置来自表里的数，不能再汇总或互相拟合。"""

from __future__ import annotations

import ast

import pytest

from tavotto.engine import (
    ai_data_conventions as conventions,
    ai_data_propose as propose,
    ai_data_recipe as recipe,
)
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_xlsx_layers import book, read


def letters(codes=("a", "ab", "bc", "c")):
    return [
        [None, "Height", "groups"],
        *[list(row) for row in zip(["High", "Low", "Control", "Wild"], [7, 5, 4, 2], codes)],
    ]


def model():
    return [
        ["Response", "method", "Marginal", "Conditional"],
        ["Mass", "none", 0.61, 0.65],
        ["Speed", "none", 0.13, 0.33],
        ["Length", "none", 0.35, 0.35],
        ["Age", "none", 0.53, 0.86],
    ]


def claims():
    return [
        ["Independ.Claim", None, "Test.Type", "DF", "Crit.Value", "P.Value"],
        ["Age ~ Length", None, "coef", 4.2, 1.3, 0.22],
        ["Height ~ Age", None, "coef", 3.1, 2.5, 0.15],
        ["Mass ~ Age", None, "coef", 10.2, 0.1, 0.84],
        ["Age ~ Speed", None, "coef", 7, 1.1, 0.75],
    ]


def views(tmp_path, rows, region="A1:C5", **kwargs):
    path = book(tmp_path, rows)
    return _proposed_items(tmp_path, table=path.name, sheet="Raw", region=region, **kwargs)


def check(items, label, ys):
    assert items and [it["title_code"] for it in items] == ["ranking_points"]
    it = items[0]
    v = it["values"]
    assert (v["x"], v["y"], v["group"], v["unit"]) == (label, ys, None, None)
    assert v["layers"] == [{"mark": "points", "role": "main", "summary": "none"}]
    assert it["facts"]["rows"] == 4 and not it["unplotted"]["count"]
    assert not it.get("error")


@pytest.mark.parametrize("codes", ["aaaa", "aabb", "abcd", ("a", "ab", "bc", "c")])
def test_treatment_labels_survive_tied_distinct_or_overlapping_letters(tmp_path, codes):
    check(views(tmp_path, letters(codes)), "col1", ["Height"])


def test_recognition_depends_on_the_selected_cells_only(tmp_path):
    rows = [["Another report", "Mass", "groups"], ["Control", 99, "a"], [], *letters()]
    check(views(tmp_path, rows, "A4:C8", header_rows={"t.xlsx": 4}), "col1", ["Height"])


def test_marginal_and_conditional_share_each_response_label(tmp_path):
    check(views(tmp_path, model(), "A1:D5"), "Response", ["Marginal", "Conditional"])


def test_claims_keep_their_own_probability_and_no_fit(tmp_path):
    check(views(tmp_path, claims(), "A1:F5"), "Independ.Claim", ["P.Value"])


def test_explicit_name_disambiguates_two_distinct_text_columns(tmp_path):
    rows = [
        ["Site", "Direction", "Amount"],
        ["Wood", "N", 2],
        ["Bay", "E", 3],
        ["Hill", "S", 5],
        ["Lake", "W", 8],
    ]
    items = views(tmp_path, rows, answers={"x": "Site", "y": "Amount"})
    assert items[0]["title_code"] == "ranking_points"
    assert items[0]["values"]["x"] == "Site"


def test_a_user_selected_group_is_not_overridden(tmp_path):
    items = views(tmp_path, letters("aabb"), answers={"x": "groups", "y": "Height"})
    assert items[0]["values"]["x"] == "groups"
    assert items[0]["title_code"] == "points_mean"


def test_named_axis_in_a_request_wins(tmp_path):
    items = views(tmp_path, model(), "A1:D5", hint="以 Conditional 为横轴，Marginal 为纵轴")
    assert items[0]["values"]["x"] == "Conditional"


def test_different_fields_are_not_automatically_joined_by_a_user_pick(tmp_path):
    items = views(tmp_path, model(), "A1:D5", answers={"x": "Response", "y": ["Conditional"]})
    assert items[0]["values"]["x"] == "Response" and items[0]["values"]["y"] == ["Conditional"]


@pytest.mark.parametrize(
    "rows,cell,change",
    [
        (letters, (0, 2), "replicates"),
        (letters, (0, 0), "Patient ID"),
        (letters, (0, 1), "SEM"),
        (letters, (1, 0), "Low"),
        (letters, (1, 1), 4),
        (letters, (2, 1), None),
        (letters, (3, 2), "ac"),
        (letters, (3, 2), "cc"),
        (letters, (4, 2), "control"),
        (letters, (4, 2), "1"),
        (model, (0, 0), "Phase"),
        (model, (0, 3), "Condition"),
        (model, (1, 0), "Length"),
        (model, (1, 1), "other"),
        (model, (1, 2), -0.1),
        (model, (2, 3), 0.12),
        (model, (2, 3), 1.2),
        (model, (3, 3), None),
        (claims, (0, 0), "Patient"),
        (claims, (0, 3), "Time"),
        (claims, (0, 4), "Estimate"),
        (claims, (1, 2), "anova"),
        (claims, (1, 3), 0),
        (claims, (2, 4), "not estimated"),
        (claims, (2, 5), 1.02),
    ],
)
def test_incomplete_or_contradictory_records_are_not_evidence(tmp_path, rows, cell, change):
    data = rows()
    i, j = cell
    data[i][j] = change
    path = book(tmp_path, data)
    s = read(path, region=f"A1:{'F' if rows is claims else 'D' if rows is model else 'C'}5")
    assert recipe._report_axes(s) is None


def test_group_names_alone_are_not_a_statistical_report(tmp_path):
    assert conventions.report_header(["Plot", "Response", "groups"]) is None
    assert conventions.report_header(["Treatment", "Response", "groups"]) == "letters"
    rows = [
        ["Plot", "Response", "groups"],
        ["Wood", 2, "a"],
        ["Bay", 3, "a"],
        ["Hill", 8, "b"],
        ["Lake", 1, "b"],
    ]
    assert views(tmp_path, rows)[0]["values"]["x"] == "groups"


@pytest.mark.parametrize("column", [None, "col1", "Treatment"])
def test_only_a_missing_source_name_is_omitted_from_the_axis_title(tmp_path, column):
    rows = letters()
    rows[0][0] = column
    path = book(tmp_path, rows)
    result = propose.propose(
        tmp_path,
        project="p",
        folder=None,
        table=path.name,
        sheet="Raw",
        region="A1:C5",
        render="lazy",
        understand=False,
    )
    try:
        first = result["items"][0]
        session, item = propose.get_item("p", result["session"], first["id"])
        script = session.dir / "tavotto_figures" / (item.stem + ".py")
        names = {
            node.targets[0].id: ast.literal_eval(node.value)
            for node in ast.parse(script.read_text(encoding="utf8")).body
            if isinstance(node, ast.Assign)
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id in ("X", "XLABEL")
        }
        assert names == {"X": column or "col1", "XLABEL": column or ""}
    finally:
        propose.discard("p", result["session"])


def test_report_with_long_claims_uses_the_existing_horizontal_layout(tmp_path):
    rows = claims()
    for row in rows[1:]:
        row[0] = "Coastal ecosystem, " + row[0]
    path = book(tmp_path, rows)
    result = propose.propose(
        tmp_path,
        project="p",
        folder=None,
        table=path.name,
        sheet="Raw",
        region="A1:F5",
        render="lazy",
        understand=False,
    )
    try:
        session, item = propose.get_item("p", result["session"], result["items"][0]["id"])
        assert item.recipe.orient == "h"
        assert item.recipe.x == "Independ.Claim" and item.recipe.y == ("P.Value",)
    finally:
        propose.discard("p", result["session"])
