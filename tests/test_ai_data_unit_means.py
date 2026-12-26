# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""确认了「重复测量」之后，汇总按个体等权（ADR 0178 修订 2026-12-26 二）。

三件样品的 Ra 各涨 0.04 nm；每件每个时刻扫了几个点不一样多。按行等权时汇总线由升变降，数据一行没丢、校验与指纹全过。"""

from __future__ import annotations

import statistics
from dataclasses import replace

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as R, ai_data_template as tpl
from tests.test_ai_data_propose import commit, project, propose, put  # noqa: F401

BASE = {"S1": 0.2, "S2": 0.3, "S3": 0.4}
UNEVEN = [(1, 1, 8), (3, 3, 3), (8, 1, 1)]


def scans(counts, first="Time_h", names=(0, 1, 2)):
    """每个时刻（或条件）每件样品各扫 `counts` 个点，读数都等于样品自己的真值。"""
    rows = [[first, "Sample_ID", "AFM_field", "Ra_nm"]]
    for k, (name, ns) in enumerate(zip(names, counts)):
        for (sid, base), n in zip(BASE.items(), ns):
            rows += [[name, sid, f"T{k}_{sid}_F{j}", round(base + 0.02 * k, 4)] for j in range(n)]
    return rows


def candidates(tmp_path, rows, picks, unit="Sample_ID"):
    put(tmp_path, "t.csv", rows)
    values = adf.inspect_data_source(tmp_path / "t.csv", v2=True)
    res = R.default_candidates(
        adf.profile_folder(tmp_path),
        table="t.csv",
        confirmed=R.Confirmed("repeated", unit),
        values=values,
        picks=picks,
    )
    assert isinstance(res, R.Candidates), res
    return {i.code: i.recipe for i in res.items}, values


def band(values, recipe):
    d = tpl.trend_data(
        values.columns, values.rows, recipe.x, list(recipe.y), None, None, recipe.unit, False
    )
    return tpl.trend_centers(tpl.trend_unit_pool(d, "", "", recipe.y[0]), "mean_sd")


@pytest.mark.parametrize("counts", [UNEVEN, [(3, 3, 3)] * 3, [(1, 1, 1)] * 3])
def test_the_summary_line_does_not_depend_on_how_many_fields_were_scanned(tmp_path, counts):
    got, values = candidates(
        tmp_path, scans(counts), {"x": "Time_h", "y": "Ra_nm", "group": "none"}
    )
    recipe = got["line_band"]
    assert recipe.unit == "Sample_ID"
    xs, mid, lo, hi = band(values, recipe)
    assert xs == [0, 1, 2] and mid == pytest.approx([0.30, 0.32, 0.34])
    assert [(b - a) / 2 for a, b in zip(lo, hi)] == pytest.approx([0.1] * 3)  # 样品之间的 SD
    line = next(e for e in tpl.expected_fingerprints(values, recipe) if e["part"] == "xy")
    flat = [v for pair in zip(xs, mid) for v in pair]
    assert line["digest"] == adf.digest(flat, (3, 2))


def test_every_reading_is_still_drawn(tmp_path):
    got, values = candidates(
        tmp_path, scans(UNEVEN), {"x": "Time_h", "y": "Ra_nm", "group": "none"}
    )
    dots = next(
        e for e in tpl.expected_fingerprints(values, got["line_band"]) if e["part"] == "offsets"
    )
    assert dots["digest"]["shape"] == [len(values.rows), 2]


def test_a_fitted_line_is_not_offered_when_a_sample_was_measured_again(tmp_path):
    picks = {"x": "Time_h", "y": "Ra_nm", "group": "none"}
    assert "scatter_fit" not in candidates(tmp_path, scans(UNEVEN), picks)[0]
    assert "scatter_fit" in candidates(tmp_path, scans([(1, 1, 1)] * 3), picks)[0]


def test_group_means_count_each_sample_once(tmp_path):
    rows = scans([(1, 1, 8), (8, 1, 1)], "Treatment", ("A", "B"))
    got, values = candidates(tmp_path, rows, {"x": "Treatment", "y": "Ra_nm", "group": "none"})
    for code in ("points_mean", "bar_error"):
        recipe = got[code]
        assert recipe.unit == "Sample_ID", code
        d = tpl.comparison_data(
            values.columns,
            values.rows,
            "Treatment",
            "Ra_nm",
            None,
            None,
            "as_given",
            unit=recipe.unit,
        )
        means = [statistics.mean(v) for _ci, v in tpl.comparison_unit_cells(d, "", "")]
        assert means == pytest.approx([0.30, 0.32]), code
        assert tpl.cell_counts(d) == [3]  # 类别下的 n 是样品数
    assert "box_points" not in got  # 每组只有 3 件样品，10 个读数不能充样本量


def test_one_sample_measured_many_times_gets_no_error_band(tmp_path):
    rows = [["Time_h", "Sample_ID", "Ra_nm"]]
    rows += [[t, "S1", 0.2 + 0.01 * t + 0.001 * j] for t in range(4) for j in range(5)]
    rows += [[t, "S2", 0.3 + 0.01 * t] for t in range(1)]
    got, _ = candidates(tmp_path, rows, {"x": "Time_h", "y": "Ra_nm", "group": "none"})
    assert "line_band" not in got


@pytest.mark.parametrize("counts, blocked", [(UNEVEN, True), ([(1, 1, 1)] * 3, False)])
@pytest.mark.parametrize("code", ["line_band", "scatter_fit"])
def test_a_recipe_from_elsewhere_cannot_weigh_by_row_either(tmp_path, counts, blocked, code):
    """AI 或参考图给的方案没写个体列：同一件样品在同一时刻测了几次时过不了校验；各测一次时两种算法相同，放行。"""
    picks = {"x": "Time_h", "y": "Ra_nm", "group": "none"}
    recipe = candidates(tmp_path, scans([(1, 1, 1)] * 3), picks)[0][code]
    put(tmp_path, "t.csv", scans(counts))
    problems = R.validate_recipe(
        adf.profile_folder(tmp_path),
        replace(recipe, unit=None),
        confirmed=R.Confirmed("repeated", "Sample_ID"),
        values=adf.inspect_data_source(tmp_path / "t.csv", v2=True),
    )
    assert ("unit_required" in {p.code for p in problems}) is blocked


@pytest.mark.parametrize(
    ("rows", "picks", "code"),
    [
        (scans(UNEVEN), {"x": "Time_h"}, "line_band"),
        (scans([(1, 1, 8), (8, 1, 1)], "Treatment", ("A", "B")), {"x": "Treatment"}, "points_mean"),
        (scans([(1, 1, 8), (8, 1, 1)], "Treatment", ("A", "B")), {"x": "Treatment"}, "bar_error"),
    ],
)
def test_the_script_draws_what_was_checked(project, rows, picks, code):
    """经接口走到落图：真跑脚本、核对画出的数，依据里样品数与测量值个数分开。"""
    _m, client, figs, _s = project
    put(figs, "data/t.csv", rows)
    answers = {**picks, "y": "Ra_nm", "group": "none", "design": "repeated", "unit": "Sample_ID"}
    out = propose(client, answers=answers).get_json()
    item = next(i for i in out["items"] if i["title_code"] == code)
    assert item["values"]["unit"] == "Sample_ID"
    assert (item["facts"]["units"], item["facts"]["unit_column"]) == (3, "Sample_ID")
    assert item["facts"]["drawn"] == len(rows) - 1
    done = commit(client, out["session"], item["id"]).get_json()
    assert done["task"]["outcome"] == "completed", done
