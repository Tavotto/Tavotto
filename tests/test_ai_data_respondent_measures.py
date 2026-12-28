"""被试的多种结果要逐项给出。编号不能当测量，编号重复也不能替用户确认配对。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_propose as propose, ai_data_recipe as recipe
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_xlsx_layers import book, read

COHORT = "Group (0:control 1:active)"
COUNTS = ["Number_accept", "Nr_reject", "Nr_neutral_trials", "Nr_missed"]
COEFS = ["weight1", "weight2", "weight3"]


def results():
    rows = [["Subject", COHORT, *COUNTS]]
    for i in range(1, 33):
        rows.append([i, i % 2, i + 1, 100 - i, 25 + (i % 3), 10 - (i % 3)])
    rows[1][2] -= 1
    return rows


def coefficients():
    rows = [["id", *COEFS, "occasion"]]
    for k, name in enumerate(["first", "second"]):
        for i in range(1, 21):
            rows.append([i, i / (i + 1 + k), i / (i + 4) + 0.02 * k, (i + k) / 35, name])
    return rows


def test_each_response_is_available_including_the_incomplete_total(tmp_path):
    book(tmp_path, results())
    items = _proposed_items(tmp_path)
    assert [c["quantity"] for c in items] == COUNTS
    for c, name in zip(items, COUNTS, strict=True):
        assert c["values"]["x"] == COHORT and c["values"]["y"] == [name]
        assert c["title_code"] == "points_mean"
        assert c["facts"]["rows"] == 32 and c["unplotted"]["count"] == 0
        assert "reading" not in c


def test_repeated_codes_show_all_parameters_without_assuming_pairing(tmp_path):
    book(tmp_path, coefficients())
    out = propose.propose(
        tmp_path, project=str(tmp_path), folder=None, render="lazy", understand=False
    )
    try:
        first = out["items"][:3]
        assert [c["values"]["y"] for c in first] == [[c] for c in COEFS]
        assert [c["quantity"] for c in first] == COEFS
        assert all(c["values"]["x"] == "occasion" and c["facts"]["rows"] == 40 for c in first)
        assert all(c["title_code"] != "paired_lines" and "reading" not in c for c in out["items"])
        assert {"question_code": "pick_pairing", "answer": {"design": "unsure"}} in out["defaults"]
    finally:
        if session := out.get("session"):
            propose.discard(str(tmp_path), session)


def test_user_selects_a_paired_outcome(tmp_path):
    book(tmp_path, coefficients())
    items = _proposed_items(
        tmp_path, answers={"group": "occasion", "design": "paired", "y": COEFS[1]}
    )
    assert items[0]["title_code"] == "paired_lines"
    assert items[0]["values"]["y"] == [COEFS[1]]


@pytest.mark.parametrize("change", ["dup", "id", "float", "name", "negative", "gap"])
def test_unrelated_measurements_are_not_a_count_panel(tmp_path, change):
    rows = results()
    if change == "dup":
        rows[-1][0] = rows[2][0]
    elif change == "id":
        rows[0][0] = "Age"
    elif change == "float":
        rows[4][2] = 0.56
    elif change == "name":
        rows[0][-1] = "Unknown"
    elif change == "negative":
        rows[3][3] = -1
    elif change == "gap":
        rows[2][2] = None
    assert recipe._respondent_measures(read(book(tmp_path, rows))) is None


@pytest.mark.parametrize("change", ["gap", "duplicates", "label", "missing", "different"])
def test_two_occasions_need_one_value_per_id_and_measure(tmp_path, change):
    rows = coefficients()
    if change == "gap":
        rows.pop()
    elif change == "duplicates":
        rows[-1][0] = rows[-2][0]
    elif change == "label":
        rows[0][2] = "weight4"
    elif change == "missing":
        rows[5][1] = None
    elif change == "different":
        rows[0][3] = "volume3"
    assert recipe._respondent_measures(read(book(tmp_path, rows))) is None
