"""每个样品是一条沿等距分段展开、各自归一的曲线。横轴可以出现在第一条空列之后。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_recipe as recipe
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_xlsx_layers import book, read

SERIES = ["Control-A", "Treated-A", "Control-B", "Treated-B"]


def fractions(scale=100):
    values = [2, 6, 18, 24, 15, 12, 12, 7, 3, 1]
    rows = [[None, "Fraction #", *SERIES]]
    for i in range(len(values)):
        line = [values[(i + offset) % len(values)] * scale / 100 for offset in range(4)]
        rows.append([None, i + 1, *line])
    return rows


@pytest.mark.parametrize(("gap", "scale"), [(True, 100), (False, 1)])
def test_compare_all_normalized_distributions_in_column_order(tmp_path, gap, scale):
    rows = fractions(scale)
    rows[3][-1] += 2e-8 * scale
    if not gap:
        rows = [row[1:] for row in rows]
    path = book(tmp_path, rows)
    s = read(path)
    assert s.rows[2][-1] == str(rows[3][-1])
    items = _proposed_items(tmp_path)
    assert items[0]["title_code"] == "line_points"
    assert items[0]["values"]["x"] == "Fraction #"
    assert items[0]["values"]["y"] == SERIES
    assert not any(c.get("reading") for c in items)


def test_explicit_channel_pair_is_not_overruled(tmp_path):
    book(tmp_path, fractions())
    result = _proposed_items(tmp_path, answers={"x": SERIES[0], "y": SERIES[1]})[0]
    assert (result["values"]["x"], result["values"]["y"]) == (SERIES[0], [SERIES[1]])


@pytest.mark.parametrize(
    "fault",
    ["label", "blank", "step", "id", "unit", "sum", "scales", "negative", "overflow", "count"],
)
def test_profiles_need_an_explicit_grid_and_consistent_normalization(tmp_path, fault):
    rows = fractions()
    if fault == "label":
        rows[0][1] = "test"
    elif fault == "blank":
        rows[7][2] = None
    elif fault == "step":
        rows[2][1] = 2.5
    elif fault == "id":
        rows[0][1] = "Subject ID"
    elif fault == "unit":
        rows[0][-1] += " (mg)"
    elif fault == "sum":
        rows[2][-1] += 0.4
    elif fault == "scales":
        for row in rows[1:]:
            row[3] /= 100
    elif fault == "negative":
        rows[1][2] -= 3
        rows[2][2] += 3
    elif fault == "overflow":
        rows[1][2] = rows[2][2] = 1e308
    elif fault == "count":
        rows[0][-1] = "n"
    s = read(book(tmp_path, rows))
    assert recipe._distribution_profiles(s) is None
