"""列名末尾是复合单位（`比表面积_m2_g`、`电导率_S_m`）时不拆：只取最后一节会把 m²/g 说成 g。

判据的主语是 `ai_data_figure.unit_suffix`：单位前面那一节本身也像单位（闭集 `UNITS`、常见的额外单位记号、`m2` / `cm3` 这类幂次写法）
= 复合单位，整个不认——轴标题原样显示列名，「同单位才能画在一根轴上」的比较也当作没有单位。
"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as R


@pytest.mark.parametrize(
    "col",
    ["比表面积_m2_g", "电导率_S_m", "dose_mg_kg", "flow_mL_min", "torque_N_m", "density_g_cm3"],
)
def test_a_compound_unit_is_not_split_into_a_wrong_single_unit(col):
    assert adf.unit_suffix(col) is None
    assert adf.axis_label(col) == col
    assert R._unit_of(col) is None


@pytest.mark.parametrize(
    ("col", "label"),
    [
        ("voltage_mV", "voltage (mV)"),
        ("比表面积_g", "比表面积 (g)"),
        ("stress_sd_kPa", "stress_sd (kPa)"),  # 前一节不是单位：照旧
        ("my_value", "my_value"),
        ("m2_g", "m2_g"),  # 整个列名就是「单位_单位」：不拆
        ("_g", "_g"),
    ],
)
def test_single_units_are_labelled_as_before(col, label):
    assert adf.axis_label(col) == label


def test_a_compound_unit_does_not_count_as_the_same_unit_as_its_last_part():
    """`a_m2_g` 与 `b_g` 不是同一个单位：以前都被认成 g。"""
    assert R._unit_of("b_g") == "g" and R._unit_of("a_m2_g") is None
