# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""两列是同一个量的两次测量（实测 / 预测、方法 A / B、前 / 后）：等比例散点 + y = x 参考线（ADR 0178 修订 2026-12-11）。

判据的主语：推荐那张图的画法；拿不准的表一律照旧。
"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf
from tests.test_ai_data_profile import make_xlsx
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401

XS = (5.1, 8.9, 2.0, 5.3, 1.2, 8.6, 3.4, 7.0)
DIFF = (0.3, -0.4, 0.1, 0.5, -0.1, 0.2, -0.3, 0.4)


def csv(x, y, pairs):
    return f"{x},{y}\n" + "".join(f"{a:g},{b:g}\n" for a, b in pairs)


NEAR = [(a, a + d) for a, d in zip(XS, DIFF)]


def top(project, text):
    _m, client, figs, _state = project
    (figs / "data").mkdir(exist_ok=True)
    (figs / "data" / "t.csv").write_text(text, encoding="utf-8")
    out = propose(client, render="lazy", understand=False).get_json()
    assert out["kind"] == "candidates", out
    return out


@pytest.mark.parametrize(
    ("x", "y"),
    [
        ("measured_MPa", "predicted_MPa"),
        ("SBP_before", "SBP_after"),
        ("method_a", "method_b"),
    ],
)
def test_two_measurements_of_one_quantity_get_the_identity_line(project, x, y):
    _m, client, figs, _state = project
    out = top(project, csv(x, y, NEAR))
    assert [i["title_code"] for i in out["items"]] == ["scatter_identity", "scatter_fit"]
    first = out["items"][0]
    assert first["recommended"] and first["facts"]["drawn"] == len(XS)
    assert client.get(first["thumbnail_url"]).status_code == 200
    done = commit(client, out["session"], first["id"])
    assert done.status_code == 200 and done.get_json()["data_check"] == "verified", done.get_json()
    (script,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    text = script.read_text(encoding="utf-8")
    assert "aspect='equal'" in text and "set_xticks(ax.get_yticks())" in text


@pytest.mark.parametrize("file_format", ["csv", "xlsx"])
@pytest.mark.parametrize("same_unit", [True, False], ids=["same-unit", "mixed-units"])
def test_identity_line_uses_the_units_row(project, file_format, same_unit):
    """相同的原始数值，只有相同单位才可用 y = x 比较。"""
    _m, client, figs, _state = project
    folder = figs / "data"
    folder.mkdir()
    columns = ["roughness_before", "roughness_after"]
    units = ["nm", "nm" if same_unit else "um"]
    path = folder / f"roughness.{file_format}"
    if file_format == "xlsx":
        make_xlsx(path, {"Raw": [columns, units, *NEAR]})
        summary = adf.inspect_data_source(path, "Raw", v2=True)
    else:
        header = ",".join(columns) + "\n" + ",".join(units) + "\n"
        body = "".join(f"{a:g},{b:g}\n" for a, b in NEAR)
        path.write_text(header + body, encoding="utf-8")
        summary = adf.read_text_table(path).summary
    assert summary.col_units == dict(zip(columns, units))
    assert len(summary.rows) == len(NEAR)

    resp = propose(client, render="lazy", understand=False)
    out = resp.get_json()
    assert resp.status_code == 200 and out["kind"] == "candidates", out
    codes = [item["title_code"] for item in out["items"]]
    assert "scatter_fit" in codes
    if same_unit:
        assert any(
            item["title_code"] == "scatter_identity" and item["recommended"]
            for item in out["items"]
        )
    else:
        assert "scatter_identity" not in codes


@pytest.mark.parametrize(
    "text",
    [
        csv("height_cm", "weight_kg", NEAR),  # 单位不同
        csv("x_nm", "y_nm", NEAR),  # 一对位置坐标，不是同一个量测了两次
        csv("alpha", "beta", NEAR),  # 没有单位，名字也没有共同的词
        csv("measured_MPa", "predicted_MPa", [(a, a * 10) for a in XS]),  # 量级不同
        csv("measured_MPa", "predicted_MPa", [(a, 10 - b) for a, b in NEAR]),  # 反着变
        csv("measured_MPa", "predicted_MPa", NEAR[:5]),  # 点太少
        csv("time_set", "time_read", sorted(NEAR)),  # 横轴按行递增，更像有序的横轴
    ],
    ids=["units", "position", "names", "scale", "negative", "few", "ordered"],
)
def test_anything_unclear_is_left_alone(project, text):
    assert "scatter_identity" not in [i["title_code"] for i in top(project, text)["items"]]


def test_a_supplied_error_column_keeps_its_error_bars(project):
    text = "measured_MPa,predicted_MPa,predicted_sd_MPa\n" + "".join(
        f"{a:g},{b:g},0.2\n" for a, b in NEAR
    )
    codes = [i["title_code"] for i in top(project, text)["items"]]
    assert "line_err" in codes and "scatter_identity" not in codes


def test_tiny_values_do_not_break_the_recommendation(project):
    tiny = [(a * 1e-100, b * 1e-100) for a, b in NEAR]
    assert top(project, csv("measured_MPa", "predicted_MPa", tiny))["items"]
