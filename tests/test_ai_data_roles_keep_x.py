"""「读懂数据」并进规则时的一条保护（ADR 0178 修订 2026-11-28）：规则选作横轴的列被模型判成「重复 / 批次编号」并建议没有横轴，
而去掉之后**既没有横轴也没有分组**——不采纳，保持规则的结果（图不该只剩一张直方图）。

判据的主语是「并进模型建议之后的默认横轴 / 纵轴 / 分组」。对照都在：还有分组列可比时照常采纳（题库 RC-01）、判成行号时照常采纳。
来源是真模型在公开数据集上的实测（`npk` 的区组号、按批次记的读数）；这里只用假模型回放，不发任何请求。
"""

from __future__ import annotations

import pytest

from tests.test_ai_data_roles import BY_ID, final, run_case

BLOCKS = "block,yield\n" + "".join(
    f"{b},{50 + b * 2 + r * 1.5:.1f}\n" for b in range(1, 7) for r in range(4)
)


def case_of(name: str, text: str) -> dict:
    return {"id": name, "title": name, "tables": {f"{name}.csv": text}, "hint": None}


def answer(block_role: str) -> dict:
    return {
        "columns": [{"name": "block", "role": block_role}, {"name": "yield", "role": "measure"}],
        "picks": {"y": ["yield"], "x": "none", "group": "none"},
    }


def test_a_replicate_unit_x_is_kept_when_dropping_it_would_leave_only_a_distribution(tmp_path):
    case = case_of("blocks", BLOCKS)
    rules = run_case(case, tmp_path, conn=None).rules
    assert rules["x"] == "block" and rules["y"] == ["yield"] and rules["group"] is None
    run, _ = final(case, tmp_path, answer("replicate_unit"))
    assert run.state == "ready"
    assert run.model == rules, "区组号被判成重复编号、又没有别的分组：横轴保留"


@pytest.mark.parametrize("role", ["row_id", "other"])
def test_an_x_judged_a_row_number_or_a_note_is_still_dropped(tmp_path, role):
    """对照：模型说它是行号 / 备注（不是可比的单位）——照常采纳「没有横轴」，这才是「流水号被当成了轴」。"""
    case = case_of("serial", BLOCKS)
    run, _ = final(case, tmp_path, answer(role))
    assert run.state == "ready" and run.model["x"] is None and run.model["y"] == ["yield"]


def test_with_a_group_left_to_compare_the_replicate_unit_x_is_dropped_as_before(tmp_path):
    """对照（题库 RC-01）：有处理组可比时，批次号不当横轴——保护不该拦这一种。"""
    case = BY_ID["RC-01"]
    run, _ = final(case, tmp_path, case["model_answer"])
    assert run.model == {"x": None, "y": ["expression"], "group": "condition"}


# --------------------------------------------------------------------------- 宽表约定不被「读懂数据」推翻（ADR 0178 修订 2026-12-09，F3）
WIDE = "time_h,ctrl,drugA,drugB\n" + "".join(
    f"{t},{1 + 0.1 * t:.2f},{1 + 0.15 * t:.2f},{1 + 0.2 * t:.2f}\n" for t in range(13)
)
WIDE_ROWNAMES = "rownames,ctrl,drugA,drugB\n" + "".join(
    f"{t + 1},{1 + 0.1 * t:.2f},{1 + 0.15 * t:.2f},{1 + 0.2 * t:.2f}\n" for t in range(13)
)


def wide_answer(first: str, first_role: str, **roles: str) -> dict:
    cols = [{"name": first, "role": first_role}]
    cols += [{"name": c, "role": r} for c, r in roles.items()]
    return {"columns": cols, "picks": {"y": ["drugB"], "x": "drugA", "group": "none"}}


def test_a_first_column_judged_row_id_is_kept_as_x_when_it_is_not_objectively_a_row_number(
    tmp_path,
):
    """路径 B：0..12 步长 1 的 `time_h` 被模型当成行号。名字不像行号、取值也不是每行 +1 的整数计数——宽表约定保留，横轴仍是 `time_h`、三条线都在。"""
    case = case_of("wide", WIDE)
    rules = run_case(case, tmp_path, conn=None).rules
    assert rules["x"] == "time_h" and rules["y"] == ["ctrl", "drugA", "drugB"]
    ans = wide_answer("time_h", "row_id", ctrl="measure", drugA="ordered_x", drugB="measure")
    run, _ = final(case, tmp_path, ans)
    assert run.state == "ready"
    assert run.model["x"] == "time_h"
    assert "drugA" not in run.model["y"] or run.model["y"] == ["ctrl", "drugB"]
    assert run.model["x"] != "drugA"


def test_a_real_row_number_first_column_is_still_vetoed(tmp_path):
    """对照：名字就是行号（`rownames`）的首列，模型说 `row_id` 照常采纳（那才是「流水号被当成了轴」）。"""
    case = case_of("rownames", WIDE_ROWNAMES)
    ans = {
        "columns": [
            {"name": "rownames", "role": "row_id"},
            {"name": "ctrl", "role": "measure"},
            {"name": "drugA", "role": "measure"},
            {"name": "drugB", "role": "measure"},
        ],
        "picks": {"y": ["ctrl", "drugA", "drugB"], "x": "none", "group": "none"},
    }
    run, _ = final(case, tmp_path, ans)
    assert run.state == "ready" and run.model["x"] != "rownames"


def test_when_the_model_vetoes_one_of_several_series_only_that_one_is_dropped(tmp_path):
    """规则定出 `y = [ctrl, drugA, drugB]`，模型只否决 `ctrl`（判成备注）：只去掉 ctrl，横轴不动，不整体换成模型给的单列。"""
    case = case_of("wide2", WIDE)
    ans = {
        "columns": [
            {"name": "time_h", "role": "time"},
            {"name": "ctrl", "role": "note"},
            {"name": "drugA", "role": "measure"},
            {"name": "drugB", "role": "measure"},
        ],
        "picks": {"y": ["drugB"], "x": "time_h", "group": "none"},
    }
    run, _ = final(case, tmp_path, ans)
    assert run.state == "ready"
    assert run.model["x"] == "time_h"
    assert run.model["y"] == ["drugA", "drugB"]
