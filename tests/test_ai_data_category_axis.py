"""标明的类别作比较轴，避免把作图位置或等级编码当成连续自变量。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as R
from tests.test_ai_data_first_choice import _items

LABELS = ["Analyte", "Treatment", "pos_y", "Amount (mg)"]
SAMPLES = [
    [analyte, group, rank + j * 2, 0.52 * i + j * 1.3 + rank]
    for rank, analyte in enumerate(("AAA", "BBB", "CCC"))
    for j, group in enumerate(("CTRL", "Drug"))
    for i in range(6)
]
CODES = ["Subject No", "Visits", "Severity grade", "Index"]
RECORDS = [[i + 1, i % 4, i % 2, 1.7 / (i + 2)] for i in range(36)]
TWO = [*CODES, "Intensity"]
TWO_RECORDS = [[*r, (i * 2.8) % 9] for i, r in enumerate(RECORDS)]


@pytest.mark.parametrize(
    "labels,rows,x,y,group",
    [
        (LABELS, SAMPLES, "Treatment", "Amount (mg)", "Analyte"),
        (CODES, RECORDS, "Severity grade", "Index", None),
    ],
)
def test_explicit_category_precedes_incidental_coordinates(tmp_path, labels, rows, x, y, group):
    top = _items(tmp_path, labels, rows)[0]["values"]
    assert top["family"] == "comparison"
    assert (top["x"], top["y"], top["group"]) == (x, [y], group)


@pytest.mark.parametrize(
    "labels,rows",
    [
        (["Analyte", "Treatment", "Distance", "Amount"], SAMPLES),
        (LABELS, [[a, g, i, v] for i, (a, g, _, v) in enumerate(SAMPLES)]),
        (["ID", "Visits", "Severity grade", "Time (h)", "Intensity"], TWO_RECORDS),
        (["ID", "Visits", "Severity grade", "P value", "Intensity"], TWO_RECORDS),
        (["Analyte", "Treatment", "pos_x", "pos_y"], SAMPLES),
        (["Genotype", "Treatment", "pos_y", "Amount"], SAMPLES),
        (["Analyte", "Treatment", "pos_y", "Amount", "Mass"], [[*r, r[-1] + 1] for r in SAMPLES]),
        (["ID", "Visits", "Severity score", "Index"], RECORDS),
        (["ID", "Clinical grade", "Severity grade", "Index"], RECORDS),
        (CODES, [[i, visits, code * 5, v] for i, visits, code, v in RECORDS]),
        (CODES, [[i, visits, code / 2, v] for i, visits, code, v in RECORDS]),
        (TWO, TWO_RECORDS),
        (
            ["patient", "grade", "Ki67 (%)", "age"],
            [[f"P{i}", i % 3 + 1, i * 1.7, 40 + i] for i in range(30)],
        ),
        (
            ["编号", "分级", "评分", "长度"],
            [[f"P{i}", i % 3 + 1, i * 1.7, 40 + i / 3] for i in range(30)],
        ),
    ],
)
def test_uncertain_category_does_not_change_the_default(tmp_path, labels, rows):
    p = tmp_path / "t.csv"
    p.write_text("\n".join(",".join(map(str, r)) for r in [labels, *rows]) + "\n", encoding="utf-8")
    assert R._category_comparison(adf.inspect_data_source(p, v2=True)) is None


def test_explicit_x_is_not_overridden(tmp_path):
    top = _items(tmp_path, LABELS, SAMPLES, hint="x=pos_y, y=Amount (mg)")[0]["values"]
    assert top["x"] == "pos_y"


@pytest.mark.parametrize(
    "head",
    [
        ["condition", "pos x", "velocity"],
        ["Treatment", "POS_X", "Signal"],
        ["处理", "pos_x", "速度"],
    ],
)
@pytest.mark.parametrize("order", [(0, 1, 2), (2, 1, 0)])
def test_a_position_that_varies_within_a_group_stays_an_axis(tmp_path, head, order):
    rows = [
        [g, p, p * (20 - p) + i / 7 + k]
        for k, g in enumerate(("flow", "static"))
        for p in (0, 5, 10, 15, 20)
        for i in range(4)
    ]
    top = _items(tmp_path, [head[i] for i in order], [[r[i] for i in order] for r in rows])
    assert (top[0]["values"]["family"], top[0]["values"]["x"]) == ("trend", head[1])


@pytest.mark.parametrize("levels", [9, 10, 12])
def test_a_factor_too_large_to_group_keeps_the_original_default(tmp_path, levels):
    """换类别轴以后另一列分不了组，它的区分就丢了。"""
    rows = [
        [f"A{a}", t, a + 20 * (t == "Drug"), round(0.5 * i + a, 2)]
        for a in range(levels)
        for t in ("CTRL", "Drug")
        for i in range(4)
    ]
    p = tmp_path / "t.csv"
    p.write_text("\n".join(",".join(map(str, r)) for r in [LABELS, *rows]), encoding="utf-8")
    assert R._category_comparison(adf.inspect_data_source(p, v2=True)) is None
