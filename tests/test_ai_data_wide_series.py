"""宽表（第一列是时间、其余几列是各条系列的测量）导入后的默认横轴与画法（ADR 0178「修订（2026-12-09）：宽表不被 `block` 误判」）。

判据的主语：

* 默认角色量的是 `default_candidates` 返回的 `roles` 与第一名备选的画法；没有人点名（`picks` 空）、没有模型。
* 反例是**测量列里恰好有一个值出现两次**（回落一次后又回到 1.00）：这只是巧合，不是「各个个体测同一套时间点」，所以不能让整列变成 `block`，
  也就不能让宽表约定让位。真正的 `block`（每个个体同一套时间点）仍然是 `block`，那一面由 `test_ai_data_design_measure.py` 钉。
* 每条线的点数来自 `series_facts`（出图用的同一个数据准备函数），不是另算。
"""

from __future__ import annotations

from pathlib import Path

from tavotto.engine import ai_data_figure as adf, ai_data_propose as P, ai_data_recipe as R

TIME = list(range(13))
CTRL = [round(1 + 0.1 * t, 2) for t in TIME]
DRUG_B = [round(1 + 0.2 * t, 2) for t in TIME]
#: 中途回落一次（2.00 → 1.00），1.00 恰好出现两次——测量值的巧合重复
DRUG_A_DIP = [1.00, 1.20, 1.50, 1.80, 2.00, 1.00, 1.10, 1.30, 1.50, 1.70, 1.90, 2.10, 2.30]
DRUG_A_CLEAN = [round(1 + 0.15 * t, 2) for t in TIME]
#: 对照列只在三个值之间徘徊、每次回到起点值再往上走；每一段都从 1.00 起，但段与段之间只有起点那个值相同
CTRL_RESTARTS = [1.00, 1.01, 1.02, 1.03, 1.00, 1.04, 1.05, 1.06, 1.00, 1.07, 1.08, 1.09, 1.10]


def _roles_and_items(tmp_path: Path, cols: dict[str, list]):
    header = list(cols)
    n = len(next(iter(cols.values())))
    p = tmp_path / "wide.csv"
    p.write_text(
        "\n".join(
            [",".join(header)] + [",".join(str(cols[h][i]) for h in header) for i in range(n)]
        )
        + "\n",
        encoding="utf-8",
    )
    prof = adf.profile_folder(tmp_path)
    vals = adf.inspect_data_source(p, None, v2=True)
    picks: dict = {}
    for _ in range(6):
        res = R.default_candidates(
            prof, table=p.name, confirmed=R.Confirmed(), values=vals, picks=picks
        )
        if isinstance(res, R.NeedsChoice):
            picks.update(res.unsure.answer)
            continue
        return vals, res
    raise AssertionError("问题没完没了")


def test_clean_wide_table_takes_the_first_column_as_x_and_draws_three_lines(tmp_path):
    vals, res = _roles_and_items(
        tmp_path, {"time_h": TIME, "ctrl": CTRL, "drugA": DRUG_A_CLEAN, "drugB": DRUG_B}
    )
    assert vals.layout == "wide" and vals.design == {}
    assert res.roles["x"] == "time_h" and res.roles["y"] == ["ctrl", "drugA", "drugB"]
    first = res.items[0]
    assert first.code == "line_points" and first.recipe.y == ("ctrl", "drugA", "drugB")


def test_a_dip_that_repeats_only_the_start_value_does_not_turn_the_wide_table_upside_down(
    tmp_path,
):
    """路径 A 的回归：drugA 回落一次、1.00 出现两次时，从前整列被判 `block`，横轴落到 drugA、纵轴只剩 drugB，
    首选还是「均值线 + 误差带」（几乎每个 x 只有一个值）。现在与干净宽表的结果相同。"""
    vals, res = _roles_and_items(
        tmp_path, {"time_h": TIME, "ctrl": CTRL, "drugA": DRUG_A_DIP, "drugB": DRUG_B}
    )
    assert "drugA" not in vals.design
    assert res.roles["x"] == "time_h" and res.roles["y"] == ["ctrl", "drugA", "drugB"]
    first = res.items[0]
    assert first.code == "line_points" and first.recipe.x == "time_h"
    assert first.recipe.y == ("ctrl", "drugA", "drugB")


def test_a_control_column_that_restarts_from_its_first_value_is_not_a_block_either(tmp_path):
    vals, res = _roles_and_items(
        tmp_path, {"time_h": TIME, "ctrl": CTRL_RESTARTS, "drugA": DRUG_A_CLEAN, "drugB": DRUG_B}
    )
    assert "ctrl" not in vals.design
    assert res.roles["x"] == "time_h"
    assert res.items[0].code == "line_points"


def test_every_line_has_thirteen_points_in_the_basis_numbers(tmp_path):
    vals, res = _roles_and_items(
        tmp_path, {"time_h": TIME, "ctrl": CTRL, "drugA": DRUG_A_DIP, "drugB": DRUG_B}
    )
    facts = P.series_facts(vals, res.items[0].recipe)
    assert facts is not None
    assert [(s["y"], s["n"], s["x_values"]) for s in facts["series"]] == [
        ("ctrl", 13, 13),
        ("drugA", 13, 13),
        ("drugB", 13, 13),
    ]


def test_the_mean_band_is_not_the_first_choice_when_almost_every_x_has_one_value(tmp_path):
    """F2 在备选这一层的结果：一个 x 重复一次（逐点连线因此被拦）、其余每个 x 只有一个值时，从前首选「均值线 + 误差带」（每个点都是 n=1，
    算不出误差），现在带被 `band_n_small` 拒掉，只剩散点加拟合线。"""
    xs = [*range(1, 13), 12]
    _vals, res = _roles_and_items(tmp_path, {"x": xs, "y": CTRL})
    assert [c.code for c in res.items] == ["scatter_fit"]
    assert [p.code for d in res.dropped for p in d.problems if p.code == "band_n_small"] == [
        "band_n_small"
    ]


def test_the_mean_band_stays_when_every_x_has_replicates(tmp_path):
    xs = [t for t in range(1, 7) for _ in range(2)] + [7]
    _vals, res = _roles_and_items(tmp_path, {"x": xs, "y": CTRL})
    assert "line_band" in {c.code for c in res.items}
