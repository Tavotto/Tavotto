"""「读懂数据」判数据排布、两边都同意才自动套用（维护者 2026-12-13 裁决，ADR 0178 修订）。

判据的主语：模型的 `layout` 判断 → 建议里的 `answers.wide`（前端照常自动套用）。只有模型说了**且**形状判据 `wide_options` 也认才给；
模型乱写的取值只丢这一项、不拖垮列角色回答；模型没说就与从前逐字相同。
"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_roles as R

XY = "strain_1,stress_MPa_1,strain_2,stress_MPa_2\n" + "".join(
    f"{i / 100},{i * 3 + 1},{i / 90},{i * 4 - 1}\n" for i in range(10)
)
GROUPS = "Vehicle,Low dose,High dose\n" + "".join(
    f"{10 + i % 3},{12 + i % 2},{15 + i % 4}\n" for i in range(8)
)
LONG = "time,value\n" + "".join(f"{i},{i * 2}\n" for i in range(10))
TWO = "method_A,method_B\n" + "".join(f"{10 + i % 3},{11 + i % 4}\n" for i in range(8))
TEXT = "sample,value\n" + "".join(f"S{i},{i * 2}\n" for i in range(10))


def _derive(tmp_path, text, shape_extra):
    p = tmp_path / "t.csv"
    p.write_text(text, encoding="utf-8")
    entry = adf.profile_folder(tmp_path).tables[0]
    values = adf.inspect_data_source(p, v2=True)
    cols = [{"name": c, "role": "measure"} for c in values.columns]
    shape = R.validate_roles_shape({"columns": cols, "picks": {}, "cells": [], **shape_extra})
    return R.derive(entry, values, R.Judgement(shape), None)


@pytest.mark.parametrize(("text", "layout"), [(XY, "xy_pairs"), (GROUPS, "groups")])
def test_model_and_shape_agree_so_the_layout_is_suggested(tmp_path, text, layout):
    u = _derive(tmp_path, text, {"layout": layout})
    assert u.wide == layout
    assert u.to_payload("t.csv")["answers"] == {"wide": layout}  # 排布定了列角色，不另带列选择
    assert not u.empty


@pytest.mark.parametrize(
    ("text", "layout"),
    [(GROUPS, "xy_pairs"), (TEXT, "xy_pairs"), (TEXT, "groups"), (LONG, "groups"), (TWO, "groups")],
    ids=["odd-columns", "text-pairs", "text-groups", "ordered-column", "two-columns"],
)
def test_shape_disagrees_so_nothing_is_applied(tmp_path, text, layout):
    u = _derive(tmp_path, text, {"layout": layout})
    assert u.wide is None
    assert "wide" not in u.to_payload("t.csv")["answers"]


def test_a_column_subset_keeps_the_picks_instead_of_the_layout(tmp_path):
    """Codex #2845 P1：「只比 Vehicle 和 Low dose」——模型给了排布也给了部分列，排布会把整张表画进去，所以不采纳，照旧给列选择。"""
    u = _derive(
        tmp_path, GROUPS, {"layout": "groups", "picks": {"y": ["Vehicle", "Low dose"], "x": "none"}}
    )
    assert u.wide is None
    assert u.to_payload("t.csv")["answers"].get("y") == ["Vehicle", "Low dose"]


def test_without_a_layout_the_answer_is_unchanged(tmp_path):
    with_none = _derive(tmp_path, XY, {})
    assert with_none.wide is None and "wide" not in with_none.to_payload("t.csv")["answers"]


def test_a_bad_layout_value_drops_only_that_item():
    shape = R.validate_roles_shape(
        {"columns": [{"name": "a", "role": "measure"}], "picks": {}, "cells": [], "layout": "bogus"}
    )
    assert "layout" not in shape and shape["columns"] == [{"name": "a", "role": "measure"}]


def test_the_prompt_describes_both_layouts():
    p = R.system_prompt()
    assert "`layout`" in p and '"groups"' in p and '"xy_pairs"' in p
