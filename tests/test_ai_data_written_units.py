"""完整中文单位只提供量纲与刻度的证据，不改数值，也不把表中的字当成表头。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as recipe
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_xlsx_layers import book, read


@pytest.mark.parametrize(
    ("label", "unit"),
    [
        ("气温（摄氏度）", "°C"),
        ("年降雨量[毫米]", "mm"),
        ("深度（米）", "m"),
        ("深度（厘米）", "cm"),
        ("水位 (千米)", "km"),
        ("容积（立方米）", "m3"),
        ("面积（平方米）", "m2"),
        ("重量（千克）", "kg"),
        ("重量（克）", "g"),
        ("贮量（毫升）", "mL"),
        ("降水（毫米/年）", None),
        ("产量（稻米）", None),
        ("试样（高温）", None),
        ("距离（米，均值）", None),
    ],
)
def test_the_whole_suffix_has_to_mean_a_known_unit(label, unit):
    assert adf.column_unit(label) == unit


def test_different_scales_and_dimensions_get_their_own_panels(tmp_path):
    cols = ["年", "雨量（毫米）", "库容（亿立方米）", "水位（米）"]
    body = [[2010 + i, 470 + i * 5.6, 2.7 - i / 10, 19 - i**2 / 17] for i in range(10)]
    s = read(book(tmp_path, [cols, *body]))
    assert not recipe.multi_y_ok(s, cols[1:])
    top = _proposed_items(tmp_path)[0]
    assert top["title_code"] == "trend_facets"
    assert top["values"]["y"] == cols[1:] and top["values"]["panels"] == [0, 1, 2]
    assert [float(r[2]) for r in s.rows] == [r[2] for r in body]


def test_only_equal_units_can_share_a_scale(tmp_path):
    cols = [
        "年",
        "东库（亿立方米）",
        "西库 (亿立方米)",
        "池塘（立方米）",
        "池塘（m³）",
        "湖区（万立方米）",
    ]
    s = read(book(tmp_path, [cols] + [[1990 + i, i, i, i, i, i] for i in range(10)]))
    assert recipe.panel_columns(s, cols[1:]) == (0, 0, 1, 1, 2)
    assert adf.unit_shown(cols[1:3], s) == "亿立方米"
    assert recipe.multi_y_ok(s, cols[3:5])
    assert not recipe.multi_y_ok(s, cols[2:4])


def test_a_word_in_a_data_cell_cannot_create_a_unit_row(tmp_path):
    s = read(book(tmp_path, [["产品", "产量"], ["米", None], ["麦", 10], ["稻谷", 9]]))
    assert s.rows[0][0] == "米" and not s.units_row


def test_explicit_units_do_not_turn_a_restarting_coordinate_into_an_outcome(tmp_path):
    cols = ["年", "雨量（毫米）", "库容（亿立方米）", "高度（米）"]
    body = [[2010 + i, 470 + i * 5.6, 2.7 - i / 10, 13 + 0.4 * (i % 3)] for i in range(10)]
    s = read(book(tmp_path, [cols, *body]))
    assert s.design["高度（米）"] == "block"
    assert recipe.panels_default(s, None, {}) is None
