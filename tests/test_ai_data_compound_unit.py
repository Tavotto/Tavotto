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
    assert R._unit_of(col) == col.split("_", 1)[1]  # 单位比较用它自己的写法当键，不是 None


@pytest.mark.parametrize(
    ("col", "label"),
    [
        ("voltage_mV", "voltage (mV)"),
        ("比表面积_g", "比表面积 (g)"),
        ("stress_sd_kPa", "stress_sd (kPa)"),  # 前一节不是单位：照旧
        ("conc_A_mM", "conc_A (mM)"),  # 单字母 A / B / C 是系列的名字，不是安培 / 摄氏度
        ("temp_C_K", "temp_C (K)"),
        ("my_value", "my_value"),
        ("m2_g", "m2_g"),  # 整个列名就是「单位_单位」：不拆
        ("_g", "_g"),
    ],
)
def test_single_units_are_labelled_as_before(col, label):
    assert adf.axis_label(col) == label


def test_a_compound_unit_is_its_own_unit_in_compatibility_checks(tmp_path):
    """`a_m2_g` 与 `b_g` 不是同一个单位（以前都被认成 g）；也不能因为「认不出」就绕过同单位的判定：`dose_mg_kg` 与 `voltage_mV`
    不能画在一根轴上、不能并成一个值列（Codex P1）；同一个复合单位的两列可以。"""
    assert R._unit_of("b_g") == "g" and R._unit_of("a_m2_g") == "m2_g"
    assert R._unit_of("dose_mg_kg") == "mg_kg" != R._unit_of("mass_kg") == "kg"
    import csv

    folder = tmp_path / "d"
    folder.mkdir()
    with open(folder / "t.csv", "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows(
            [["t", "dose_mg_kg", "intake_mg_kg", "voltage_mV"]]
            + [[i, 1.0 + i, 2.0 + i, 3.0 + i] for i in range(6)]
        )
    s = adf.profile_folder(folder).tables[0].summary
    assert not R.multi_y_ok(s, ["dose_mg_kg", "voltage_mV"])
    assert R.multi_y_ok(s, ["dose_mg_kg", "intake_mg_kg"])
    assert not R.stack_ok(s, ["dose_mg_kg", "voltage_mV"])


def test_series_letters_do_not_make_a_compound_unit(tmp_path):
    """`conc_A_mM` / `conc_B_mM` / `conc_C_mM`：三条同单位的线，仍然能画在一根轴上（考卷 DF-10 的形状）。"""
    cols = ["conc_A_mM", "conc_B_mM", "conc_C_mM"]
    assert [R._unit_of(c) for c in cols] == ["mM"] * 3
    import csv

    folder = tmp_path / "d"
    folder.mkdir()
    with open(folder / "t.csv", "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows(
            [["time_h", *cols]] + [[i, 1.0 + i, 2.0 + i, 3.0 + i] for i in range(6)]
        )
    s = adf.profile_folder(folder).tables[0].summary
    assert R.multi_y_ok(s, cols)


def test_a_column_named_only_by_a_compound_unit_keeps_the_whole_key(tmp_path):
    """列名只有 `m2_g`（没有名字那一节）：键是完整的 `m2_g`——不能和 `mass_g` 共轴 / 并成一个值列，可以和 `surface_area_m2_g` 一起画。"""
    assert R._unit_of("m2_g") == "m2_g" == R._unit_of("surface_area_m2_g")
    assert R._unit_of("mass_g") == "g"
    import csv

    folder = tmp_path / "d"
    folder.mkdir()
    with open(folder / "t.csv", "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows(
            [["t", "m2_g", "mass_g", "surface_area_m2_g"]]
            + [[i, 1.0 + i, 2.0 + i, 3.0 + i] for i in range(6)]
        )
    s = adf.profile_folder(folder).tables[0].summary
    assert not R.multi_y_ok(s, ["m2_g", "mass_g"]) and not R.stack_ok(s, ["m2_g", "mass_g"])
    assert R.multi_y_ok(s, ["m2_g", "surface_area_m2_g"])
    assert R.stack_ok(s, ["m2_g", "surface_area_m2_g"])
