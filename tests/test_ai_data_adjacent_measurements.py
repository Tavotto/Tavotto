"""同一批样本分两栏报告。关联图不可用左边的测量去配右边的指数，即使它们列名、行数完全相同。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_recipe as R
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_xlsx_layers import book, read


def paired_tables():
    head = ["Width", "Depth", "Area", "Mass", "NDWI"]
    units = ["(cm)", "(cm)", "(cm2)", "(g)", None]
    return [
        ["Sample ID", *head, None, *head],
        [None, *units, None, *units],
        *[
            [n, 5 + n, 14 - n, n * 3, 15 + n, n / 20, None, 6 + n, 5 * n, 9 + n, None, -n / 24]
            for n in [3, 1, 10, 7, 2, 8, 4, 6, 9, 5]
        ],
    ]


def test_each_relationship_stays_in_its_own_block(tmp_path):
    s = read(book(tmp_path, paired_tables()))
    items = _proposed_items(tmp_path)
    pairs = [(i["values"]["x"], i["values"]["y"]) for i in items]
    assert pairs == [(s.columns[x], [s.columns[y]]) for x, y in [(5, 4), (5, 3), (10, 8)]]
    assert all(i["title_code"] == "scatter" and i["facts"]["rows"] == 10 for i in items)
    assert all(not i["unplotted"]["count"] and not i.get("reading") for i in items)


def test_an_explicit_comparison_can_cross_the_gap(tmp_path):
    s = read(book(tmp_path, paired_tables()))
    x, y = s.columns[1], s.columns[-1]
    first = _proposed_items(tmp_path, answers={"x": x, "y": y})[0]
    assert first["values"]["x"] == x and first["values"]["y"] == [y]


def test_when_the_second_block_also_has_mass_keep_both(tmp_path):
    rows = paired_tables()
    for row in rows[2:]:
        row[10] = row[4] + 1
    rows[0][5] = rows[0][-1] = "Normalized difference index"
    s = read(book(tmp_path, rows))
    items = _proposed_items(tmp_path)
    assert [(i["values"]["x"], i["values"]["y"]) for i in items] == [
        (s.columns[x], [s.columns[y]]) for x, y in [(5, 4), (5, 3), (10, 9), (10, 8)]
    ]


@pytest.mark.parametrize(
    "change", ["no_gap", "unit", "outlier", "flat", "name", "id", "partial", "different"]
)
def test_matched_measurement_blocks_need_full_evidence(tmp_path, change):
    rows = paired_tables()
    if change == "no_gap":
        rows = [r[:6] + r[7:] for r in rows]
    elif change == "unit":
        rows[1][8] = "(mm)"
    elif change == "outlier":
        rows[-1][-1] = -999
    elif change == "flat":
        for row in rows[2:]:
            row[5] = 0
    elif change == "name":
        rows[0][5] = rows[0][-1] = "Result"
    elif change == "id":
        rows[4][0] = rows[2][0]
    elif change == "partial":
        rows[4][4] = None
    elif change == "different":
        rows[0][3] = "Radius"
    assert not R._adjacent_measurements(read(book(tmp_path, rows)))
