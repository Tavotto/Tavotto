"""「读懂数据」只补未定的角色。按面板自动应用建议的方式，复核第二次出图。"""

from __future__ import annotations

import math

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as recipe, ai_data_roles as R
from tests.test_ai_data_category_axis import CODES, LABELS, RECORDS, SAMPLES
from tests.test_ai_data_clock_series import cycles, wind
from tests.test_ai_data_conditions import SCORES, _scores
from tests.test_ai_data_first_choice import SHUFFLED, _proposed_items
from tests.test_ai_data_named_rows import SPECIES
from tests.test_ai_data_observation_axes import _log
from tests.test_ai_data_roles_named import _answers, _read
from tests.test_ai_data_xlsx_layers import book


def _repropose(tmp_path, entry, values, picks):
    before = _proposed_items(tmp_path)[0]
    answers = _answers(entry, values, picks)
    after = _proposed_items(tmp_path, answers=answers)[0]
    assert (after["title_code"], after["values"]) == (before["title_code"], before["values"])
    assert answers == {}
    assert recipe.named_figure(entry, values, None, {})
    return after["values"]


def test_a_position_set_by_the_groups_is_not_continuous_after_reading_data(tmp_path):
    entry, values = _read(tmp_path, LABELS, SAMPLES)
    top = _repropose(tmp_path, entry, values, {"group": "Treatment"})
    assert (top["family"], top["x"], top["y"], top["group"]) == (
        "comparison",
        "Treatment",
        ["Amount (mg)"],
        "Analyte",
    )


def _alpha():
    return [
        ["Sample ID", "Chao1", "Shannon", "Simpson"],
        *[[f"A{i * 7 % 61}", 70 + i * 9 % 61, 2.1 + i / 90, i / 52] for i in range(45)],
    ]


@pytest.mark.parametrize(
    "rows,other",
    [([CODES, *RECORDS], "Intensity"), (_alpha(), "Shannon"), (cycles(), "mass")],
)
def test_guessed_defaults_yield_to_reading_data(tmp_path, rows, other):
    """按相邻列、几个指数里挑第一个得到的默认图，不当成已定。"""
    entry, values = _read(tmp_path, rows[0], rows[1:])
    assert not recipe.named_figure(entry, values, None, {})
    assert _answers(entry, values, {"y": [other]})["y"] == other


def test_a_guessed_reading_pair_yields_to_reading_data(tmp_path):
    values = _log(tmp_path)
    entry = adf.profile_folder(tmp_path).tables[0]
    assert not recipe.named_figure(entry, values, None, {})
    assert _answers(entry, values, {"x": "Date", "y": ["temp (K)"]})["y"] == "temp (K)"


def test_the_user_can_still_pick_the_position(tmp_path):
    entry, values = _read(tmp_path, LABELS, SAMPLES)
    requested = {"x": "pos_y", "y": "Amount (mg)"}
    assert not recipe.named_figure(entry, values, None, requested)
    assert not recipe.named_figure(entry, values, "按 pos_y 画", {})
    top = _proposed_items(tmp_path, answers=requested)[0]
    assert top["values"]["x"] == "pos_y"


@pytest.mark.parametrize(
    "rows,other,ys",
    [
        ([r[:2] for r in cycles()], "time", ["signal"]),
        ([SCORES, *_scores()], "其他指标", SCORES[2:4]),
        (
            [
                ["Term", "Reference count", "Direction", "Fold enrichment", "FDR"],
                *[[term, 20 + i, "+", 3.5 - i / 4, 0.003 * i] for i, term in enumerate(SPECIES)],
            ],
            "FDR",
            ["Fold enrichment"],
        ),
        (
            [
                ["Time", "Signal", "Ct/C0", "ln(Ct/C0)"],
                *[[i, 100 - i, 1 - i / 100, math.log(1 - i / 100)] for i in range(10)],
            ],
            "Signal",
            ["Ct/C0"],
        ),
    ],
)
def test_identified_measurements_survive_a_single_column_suggestion(tmp_path, rows, other, ys):
    entry, values = _read(tmp_path, rows[0], rows[1:])
    top = _repropose(tmp_path, entry, values, {"y": [other]})
    assert top["y"] == ys


def test_wind_direction_stays_on_its_own_scale(tmp_path):
    path = book(tmp_path, wind())
    entry = adf.profile_folder(tmp_path).tables[0]
    values = adf.inspect_data_source(path, v2=True)
    top = _repropose(tmp_path, entry, values, {"y": ["气温℃"]})
    assert top["panels"] == [0, 1] and top["y"] == values.columns[3:]


def test_explicit_mixtures_are_not_reduced_to_a_subset(tmp_path):
    cols = ["DrugA-1", "DrugA-2", "DrugB", "DrugC", "DrugA + DrugB", "DrugA + DrugC"]
    rows = [[i + 1, *[(i + j) % 7 for j in range(len(cols))]] for i in range(7)]
    entry, values = _read(tmp_path, ["Replicates", *cols], rows)
    top = _repropose(tmp_path, entry, values, {"y": cols[:2]})
    assert top["y"] == cols


def test_two_identified_visits_keep_both_measurements(tmp_path):
    rows = [[i + 1, x, 12.3 - i % 4] for i, x in enumerate([4, 7, 6, 11, 9, 7, 8, 3, 6, 11, 10, 5])]
    cols = ["subjects", "mass_pre", "mass_post"]
    entry, values = _read(tmp_path, cols, rows)
    top = _repropose(tmp_path, entry, values, {"y": ["mass_post"]})
    assert top["y"] == cols[1:]


def _adopted(tmp_path, rows, picks, roles):
    """按给定的列角色与选择走一遍「读懂数据」，返回自动套用建议后的首图。"""
    entry, values = _read(tmp_path, rows[0], rows[1:])
    cols = [{"name": c, "role": roles[c]} for c in rows[0]]
    shape = R.validate_roles_shape({"columns": cols, "picks": picks, "cells": []})
    answers = R.derive(entry, values, R.Judgement(shape), None).to_payload("t.csv")["answers"]
    return _proposed_items(tmp_path, answers=answers)[0]


@pytest.mark.parametrize(
    "picks",
    [
        {"y": ["mass"]},
        {"x": "width", "y": ["mass"], "group": "species"},
        {"x": "species", "y": ["mass"]},
    ],
)
def test_grouped_unordered_points_do_not_gain_a_fit_line_after_reading_data(tmp_path, picks):
    widths = SHUFFLED + [5, 1, 20, 1]  # 取整重复、次数不等
    rows = [["width", "mass", "species"]] + [
        [x, i * 2 + j, g] for i, x in enumerate(widths) for j, g in enumerate("AB")
    ]
    roles = {"width": "measure", "mass": "measure", "species": "group"}
    assert _adopted(tmp_path, rows, picks, roles)["title_code"] == "scatter"


def test_a_right_suggestion_for_a_treated_clock_table_is_adopted(tmp_path):
    rows = [["time", "dose", "response"]] + [
        [f"{h}:00", dose, 1.5 + h + 7 * i + h * i / 50]
        for i, dose in enumerate((10, 20, 40))
        for h in range(0, 24, 3)
    ]
    roles = {"time": "time", "dose": "group", "response": "measure"}
    top = _adopted(tmp_path, rows, {"x": "time", "y": ["response"], "group": "dose"}, roles)
    v = top["values"]
    assert (v["x"], v["y"], v["group"]) == ("time", ["response"], "dose")


def test_a_position_axis_suggestion_is_adopted(tmp_path):
    rows = [["condition", "pos x", "velocity"]] + [
        [g, p, p * (20 - p) + i / 7 + k]
        for k, g in enumerate(("flow", "static"))
        for p in (0, 5, 10, 15, 20)
        for i in range(4)
    ]
    roles = {"condition": "group", "pos x": "ordered_x", "velocity": "measure"}
    picks = {"x": "pos x", "y": ["velocity"], "group": "condition"}
    v = _adopted(tmp_path, rows, picks, roles)["values"]
    assert (v["family"], v["x"], v["y"], v["group"]) == (
        "trend",
        "pos x",
        ["velocity"],
        "condition",
    )


def test_a_date_axis_suggestion_is_adopted_for_followed_objects(tmp_path):
    rows = [["mouse id", "date", "body (g)", "liver (g)"]] + [
        [m, f"2024-03-{d:02}", 18 + d * 0.4 + (m * 7 + d) % 5 / 3, 1 + d * 0.03 + (m + d) % 4 / 9]
        for m in range(1, 7)
        for d in (1, 8, 15, 22)
    ]
    roles = {"mouse id": "id", "date": "time", "body (g)": "measure", "liver (g)": "measure"}
    v = _adopted(tmp_path, rows, {"x": "date", "y": ["body (g)"]}, roles)["values"]
    assert (v["x"], v["y"]) == ("date", ["body (g)"])


def test_the_column_next_to_a_grade_does_not_lock_the_value_axis(tmp_path):
    rows = [["patient", "grade", "Ki67 (%)", "age"]] + [
        [f"P{i}", i % 3 + 1, 5 + (i * 17) % 53 + i / 10, 40 + i] for i in range(30)
    ]
    roles = {"patient": "id", "grade": "group", "Ki67 (%)": "measure", "age": "measure"}
    assert _adopted(tmp_path, rows, {"x": "grade", "y": ["age"]}, roles)["values"]["y"] == ["age"]
