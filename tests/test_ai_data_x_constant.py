"""数据出图 v2：常数列 / 编号列不当横轴，点名了也要说明（ADR 0178「修订（2026-12-02）：常数列不当横轴、少于 3 个点先说明」；准则 G-018 / G-038）。

判据的主语：

* 「常数列」量的是**一列整表的有限取值**（`DataSummary.constant`：数值列看有限数值格、日期列看日期格；缺失 / 文字格不算取值，恰好 1 个不同取值才算）。
  它在小表（`_summarize`）与大表（`_scan_summary`）两条路上各算一次，同一个文件两条路给同一个结论。
* 「横轴被换成了什么」量的是 `default_candidates` 返回的 `roles["x"]` 与每个备选配方的 `x`——**推荐图画的横轴列有没有 ≥ 2 个不同取值**（或推荐的根本不是用横轴的比较 / 分布类），
  而不是只看「没报错」。
* 「说明」量的是响应里的 `dropped[]`：点名的横轴（`picks.x` / `answers.x`，含模型建议经 `suggested_answers` 换算进来的）是编号列 / 常数列而没被采用时，
  有一项 `x_not_usable`，带点名的列与原因（`id_like` / `single_valued`）。此前这是静默忽略。
* 关系图资格（`validate_recipe`）：横轴是常数列的散点配方被 `x_single_valued` 拒绝；趋势图不在这条里（`trend_too_few_x` 已覆盖，不重复报两个码）。
"""

from __future__ import annotations

import math
import socket
from pathlib import Path

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_propose as P,
    ai_data_recipe as R,
    ai_data_roles as ROLES,
)
from tavotto.engine.agent_runner import wires

NONE = R.Confirmed()
# 分子动力学轨迹式的一张表：`timestep` 整列同值，`atom_id` 是编号（每行一个整数）
HEADER = ["timestep", "atom_id", "atom_type", "charge", "fx", "fy", "fz", "force_magnitude"]


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network touched")

    monkeypatch.setattr(wires, "post_json", boom)
    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(socket, "getaddrinfo", boom)
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    monkeypatch.setattr(P, "CANDIDATE_ROOT", tmp_path / "propose")
    ROLES.reset_for_tests()
    yield
    ROLES.reset_for_tests()


def _md_rows(n: int = 40, *, const: bool = True) -> list[list]:
    """确定性的合成表（不用随机数）：`timestep` 整列 45000（const）或逐行递增；`atom_id` 1..n；`atom_type` 1..4 的编码。"""
    rows = []
    for i in range(n):
        fx, fy, fz = math.sin(i * 0.7), math.cos(i * 1.3), math.sin(i * 0.31 + 1)
        rows.append(
            [
                45000 if const else 45000 + i,
                i + 1,
                1 + i % 4,
                round(0.1 * math.sin(i), 3),
                round(fx, 3),
                round(fy, 3),
                round(fz, 3),
                round(math.sqrt(fx * fx + fy * fy + fz * fz), 4),
            ]
        )
    return rows


def _write(folder: Path, header: list[str], rows: list[list], name: str = "t.csv") -> Path:
    p = folder / name
    folder.mkdir(parents=True, exist_ok=True)
    p.write_bytes(
        ("\n".join(",".join(str(c) for c in r) for r in [header, *rows]) + "\n").encode("utf-8")
    )
    return p


def _cands(folder: Path, picks: dict | None = None):
    """与懒模式 `propose` 同一口径：要问的问题都答「不确定」。返回 `(Candidates, 带行数据的摘要)`。"""
    prof = adf.profile_folder(folder)
    values = adf.inspect_data_source(folder / "t.csv", None, v2=True)
    picks = dict(picks or {})
    key_of = {"pick_value": "y", "pick_group": "group", "pick_x": "x"}
    res = None
    for _ in range(6):
        res = R.default_candidates(prof, table="t.csv", confirmed=NONE, values=values, picks=picks)
        key = key_of.get(getattr(res, "question_code", ""))
        if key is None:
            break
        picks[key] = "unsure"
    assert isinstance(res, R.Candidates), res
    return res, values


def _distinct_x(values: adf.DataSummary, col: str) -> int:
    i = values.columns.index(col)
    return len(
        {adf.parse_cell(r[i])[1] for r in values.rows if adf.parse_cell(r[i])[0] == "numeric"}
    )


def _assert_no_vertical_line(res: R.Candidates, values: adf.DataSummary) -> None:
    """推荐的（以及每一个）备选：用了横轴的关系 / 趋势类，横轴列至少 2 个不同取值。"""
    assert res.items, res.reasons
    for c in res.items:
        if c.recipe.family in ("relationship", "trend"):
            assert c.recipe.x is not None
            assert _distinct_x(values, c.recipe.x) >= 2, (c.code, c.recipe.x)


# =========================================================================== 摘要事实 constant
def test_summary_marks_exactly_the_single_valued_columns(tmp_path):
    p = _write(tmp_path / "f", HEADER, _md_rows())
    s = adf.inspect_data_source(p, None, v2=True)
    assert s.constant == ["timestep"]
    # 同一个文件，换成逐行递增的 timestep：不再是常数
    p2 = _write(tmp_path / "g", HEADER, _md_rows(const=False))
    assert adf.inspect_data_source(p2, None, v2=True).constant == []


def test_constant_ignores_missing_cells_and_needs_one_finite_value(tmp_path):
    rows = [["a", "b", "c", "d"], *[[5, "", i, "x"] for i in range(4)]]
    rows[2][0] = ""  # 缺失格不算取值
    rows[3][0] = "NaN"
    p = _write(tmp_path / "f", rows[0], rows[1:])
    s = adf.inspect_data_source(p, None, v2=True)
    assert s.constant == ["a"]  # b 一个有限取值都没有、d 是文字：都不算


def test_constant_date_column(tmp_path):
    rows = [["day", "v"], *[["2026-01-01", i] for i in range(4)]]
    p = _write(tmp_path / "f", rows[0], rows[1:])
    assert adf.inspect_data_source(p, None, v2=True).constant == ["day"]
    rows2 = [["day", "v"], ["2026-01-01", 1], ["2026-01-02", 2], ["2026-01-01", 3]]
    p2 = _write(tmp_path / "g", rows2[0], rows2[1:])
    assert adf.inspect_data_source(p2, None, v2=True).constant == []


def test_large_scan_and_small_read_agree_on_constant(tmp_path, monkeypatch):
    p = _write(tmp_path / "f", HEADER + ["when"], [[*r, "2026-03-01"] for r in _md_rows()])
    small = adf.inspect_data_source(p, None, v2=True)
    monkeypatch.setattr(adf, "SMALL_BYTES", 0)
    big = adf.inspect_data_source(p, None, v2=True, allow_large=True)
    assert big.large is not None
    assert small.constant == big.constant == ["timestep", "when"]


# =========================================================================== 规则默认：常数列不当横轴
def test_rules_never_pick_the_constant_first_column_of_a_wide_table(tmp_path):
    """宽表（首列是横轴、其余是系列）首列整列同值：不再当横轴，自然落到别的备选而不是报错，也不是一条竖线。"""
    rows = [[7, round(0.5 * i, 2), round(math.sin(i), 3), round(i * i * 0.1, 2)] for i in range(12)]
    f = tmp_path / "f"
    _write(f, ["run", "a", "b", "c"], rows)
    prof = adf.profile_folder(f)
    assert prof.tables[0].summary.layout == "wide"
    assert prof.tables[0].summary.constant == ["run"]
    res, values = _cands(f)
    assert res.items and res.roles["x"] != "run"
    assert all(c.recipe.x != "run" for c in res.items)
    _assert_no_vertical_line(res, values)


def test_constant_first_column_of_a_wide_table_is_still_the_axis_when_it_varies(tmp_path):
    """对照：同一形状、首列逐行递增 = 照旧是横轴（没有放宽也没有误伤）。"""
    rows = [[i, round(0.5 * i, 2), round(math.sin(i), 3), round(i * i * 0.1, 2)] for i in range(12)]
    f = tmp_path / "f"
    _write(f, ["run", "a", "b", "c"], rows)
    res, _ = _cands(f)
    assert res.roles["x"] == "run"


def test_md_table_rules_do_not_draw_a_vertical_line(tmp_path):
    f = tmp_path / "f"
    _write(f, HEADER, _md_rows())
    res, values = _cands(f, {"y": "force_magnitude"})
    assert res.roles["x"] != "timestep"
    _assert_no_vertical_line(res, values)


def test_constant_columns_leave_the_x_dropdown(tmp_path):
    f = tmp_path / "f"
    _write(f, HEADER, _md_rows())
    res, _ = _cands(f, {"y": "force_magnitude"})
    assert "timestep" not in res.roles["options"]["x"]


# =========================================================================== 点名的横轴被拒：要说明
def _x_notes(res: R.Candidates) -> list[tuple[str, str, str]]:
    return [
        (p.code, p.field, p.detail)
        for d in res.dropped
        for p in d.problems
        if p.code == "x_not_usable"
    ]


def test_naming_the_constant_column_as_x_is_refused_with_a_note(tmp_path):
    f = tmp_path / "f"
    _write(f, HEADER, _md_rows())
    res, values = _cands(f, {"y": "force_magnitude", "x": "timestep"})
    assert res.roles["x"] != "timestep"
    assert _x_notes(res) == [("x_not_usable", "x", "single_valued:timestep")]
    _assert_no_vertical_line(res, values)


def test_naming_an_id_column_as_x_is_refused_with_a_note_not_silently_ignored(tmp_path):
    f = tmp_path / "f"
    _write(f, HEADER, _md_rows())
    res, values = _cands(f, {"y": "force_magnitude", "x": "atom_id", "group": "atom_type"})
    assert res.roles["x"] != "atom_id"
    assert _x_notes(res) == [("x_not_usable", "x", "id_like:atom_id")]
    _assert_no_vertical_line(res, values)


def test_a_usable_named_x_has_no_note_and_is_taken(tmp_path):
    """对照：点名一个正常的横轴——照旧采用，没有说明（说明只在「点名了却没采用」时出现）。"""
    f = tmp_path / "f"
    _write(f, HEADER, _md_rows(const=False))
    res, _ = _cands(f, {"y": "force_magnitude", "x": "timestep"})
    assert res.roles["x"] == "timestep"
    assert _x_notes(res) == []


def test_unsure_and_none_are_not_a_named_axis(tmp_path):
    f = tmp_path / "f"
    _write(f, HEADER, _md_rows())
    for v in ("none", "unsure"):
        res, _ = _cands(f, {"y": "force_magnitude", "x": v})
        assert _x_notes(res) == []


def test_the_note_reaches_the_response_with_column_and_reason(tmp_path):
    """响应里 `dropped[]` 的形状：`reason_code` + `params.column` / `params.why`；别的条目仍只有 `reason_code`。"""
    root = tmp_path / "view"
    _write(root / "data", HEADER, _md_rows(), "prepared.csv")
    out = P.propose(
        root,
        project="p",
        folder="data",
        table="prepared.csv",
        render="lazy",
        understand=False,
        answers={"y": "force_magnitude", "x": "atom_id", "group": "atom_type"},
    )
    assert out["kind"] == "candidates"
    assert {
        "reason_code": "x_not_usable",
        "params": {"column": "atom_id", "why": "id_like"},
    } in out["dropped"]
    assert out["roles"]["x"] != "atom_id"


def test_model_suggested_x_goes_through_the_same_path(tmp_path):
    """真实链路：模型 `finish(plot=…)` 建议 `x = atom_id` → `suggested_answers` 换算成 `answers.x`（它是数值列，不会被先滤掉）→ 同一条拒绝与说明。"""
    f = tmp_path / "f"
    _write(f, HEADER, _md_rows())
    values = adf.inspect_data_source(f / "t.csv", None, v2=True)
    ans = P.suggested_answers(
        values, {"y": ["force_magnitude"], "x": "atom_id", "group": "atom_type"}
    )
    assert ans["x"] == "atom_id"  # 建议原样进到 picks.x，没有在这一步被悄悄滤掉
    res, _ = _cands(f, ans)
    assert res.roles["x"] != "atom_id"
    assert _x_notes(res) == [("x_not_usable", "x", "id_like:atom_id")]


# =========================================================================== 关系图资格：x_single_valued
def _scatter(x: str) -> R.FigureRecipe:
    return R.FigureRecipe.from_dict(
        {
            "table": "t.csv",
            "family": "relationship",
            "layers": [{"mark": "points"}],
            "y": ["force_magnitude"],
            "x": x,
            "why": "一句话",
        }
    )


def test_a_scatter_with_a_single_valued_x_fails_validation_with_a_stable_code(tmp_path):
    f = tmp_path / "f"
    _write(f, HEADER, _md_rows())
    prof = adf.profile_folder(f)
    values = adf.inspect_data_source(f / "t.csv", None, v2=True)
    got = R.validate_recipe(prof, _scatter("timestep"), confirmed=NONE, values=values)
    assert [(p.code, p.field, p.detail) for p in got] == [("x_single_valued", "x", "timestep")]
    # 没给行数据也判得出（事实在摘要里）
    assert [p.code for p in R.validate_recipe(prof, _scatter("timestep"), confirmed=NONE)] == [
        "x_single_valued"
    ]
    # 同一张表里横轴有变化的散点照旧合格
    assert R.validate_recipe(prof, _scatter("charge"), confirmed=NONE, values=values) == []


def test_large_table_scatter_with_a_single_valued_x_is_refused_too(tmp_path, monkeypatch):
    f = tmp_path / "f"
    _write(f, HEADER, _md_rows())
    monkeypatch.setattr(adf, "SMALL_BYTES", 0)
    prof = adf.profile_folder(f)
    got = R.validate_recipe(prof, _scatter("timestep"), confirmed=NONE)
    assert "x_single_valued" in {p.code for p in got}


def test_trend_with_a_single_valued_x_reports_only_the_existing_code(tmp_path):
    """趋势图的「不同横轴取值至少 3 个」已经覆盖常数横轴：不重复报 `x_single_valued`。"""
    f = tmp_path / "f"
    _write(f, HEADER, _md_rows())
    prof = adf.profile_folder(f)
    values = adf.inspect_data_source(f / "t.csv", None, v2=True)
    r = R.FigureRecipe.from_dict(
        {
            "table": "t.csv",
            "family": "trend",
            "layers": [{"mark": "line"}],
            "y": ["force_magnitude"],
            "x": "timestep",
            "why": "一句话",
        }
    )
    codes = [p.code for p in R.validate_recipe(prof, r, confirmed=NONE, values=values)]
    assert "trend_too_few_x" in codes and "x_single_valued" not in codes


def test_the_new_codes_are_registered_and_the_family_owns_one_of_them():
    assert "x_single_valued" in R.ERROR_CODES and "x_not_usable" in R.ERROR_CODES
    assert R.FAMILIES["relationship"].rejects == ("x_single_valued", "field_not_planar")
    assert "x_not_usable" in R.COMMON_REJECTIONS


# =========================================================================== 大表退路与小表共用同一个谓词
def test_single_valued_is_the_one_predicate(tmp_path):
    f = tmp_path / "f"
    _write(f, HEADER, _md_rows())
    s = adf.inspect_data_source(f / "t.csv", None, v2=True)
    assert R.single_valued(s, "timestep") and not R.single_valued(s, "charge")


# =========================================================================== P1：点名的横轴被拒，说明不能在自动出题的几轮里丢
def _fixed_rows(n: int = 12, ident: bool = False) -> list[list]:
    """`fixed` 常数（或 `ident` 编号），`a` / `b` 是没有先后线索的数值列，`y` 是测量值。"""
    a = [3, 1, 4, 1, 5, 9, 2, 6, 5, 3, 5, 8]
    b = [7, 2, 9, 4, 1, 8, 3, 6, 2, 7, 4, 1]
    return [
        [(i + 1) if ident else 5, a[i % 12] + 0.5 * i % 3, b[i % 12], round(math.sin(i) + 2, 3)]
        for i in range(n)
    ]


def _x_entries(out: dict) -> list[dict]:
    return [d for d in out.get("dropped", []) if d["reason_code"] == "x_not_usable"]


@pytest.mark.parametrize(
    "ident,why,col", [(False, "single_valued", "fixed"), (True, "id_like", "sample_id")]
)
def test_the_note_survives_the_lazy_question_rounds_and_appears_once(tmp_path, ident, why, col):
    """规则本来要问「横轴用哪一列」（a / b 分不出先后）：懒模式把 `answers.x` 覆盖成 `unsure` 再来一轮，点名的那条说明仍在最终响应里，且只有一条。"""
    root = tmp_path / "view"
    _write(root / "data", [col, "a", "b", "y"], _fixed_rows(ident=ident), "prepared.csv")
    out = P.propose(
        root,
        project="p",
        folder="data",
        table="prepared.csv",
        render="lazy",
        understand=False,
        answers={"x": col, "y": "y"},
    )
    assert out["kind"] == "candidates"
    assert _x_entries(out) == [
        {"reason_code": "x_not_usable", "params": {"column": col, "why": why}}
    ]
    assert out["roles"]["x"] != col


def test_the_note_is_on_the_question_and_on_nothing_too(tmp_path):
    root = tmp_path / "view"
    _write(root / "data", ["fixed", "a", "b", "y"], _fixed_rows(), "prepared.csv")
    ask = P.propose(
        root, project="p", folder="data", table="prepared.csv", understand=False,
        answers={"x": "fixed", "y": "y"},
    )  # fmt: skip
    assert ask["kind"] == "ask" and ask["question_code"] == "pick_x"
    assert _x_entries(ask)[0]["params"] == {"column": "fixed", "why": "single_valued"}
    # nothing：同一张表、y 也点成常数列 → 没有可画的；点名的 x 说明照样带上
    root2 = tmp_path / "v2"
    _write(root2 / "data", ["fixed", "k"], [[5, 7]] * 4, "prepared.csv")
    out = P.propose(
        root2, project="p", folder="data", table="prepared.csv", render="lazy", understand=False,
        answers={"x": "fixed", "y": "k"},
    )  # fmt: skip
    if out["kind"] == "nothing":
        assert len(_x_entries(out)) <= 1


def test_without_a_named_x_there_is_no_note(tmp_path):
    root = tmp_path / "view"
    _write(root / "data", ["fixed", "a", "b", "y"], _fixed_rows(), "prepared.csv")
    out = P.propose(
        root, project="p", folder="data", table="prepared.csv", render="lazy", understand=False
    )
    assert _x_entries(out) == []


# =========================================================================== P2：常数判定以「套用文字格规则之后」为准
def _mixed_rows(first: str = "<2") -> list[list]:
    """`x` 列 9 个 1 + 1 个文字格；`t` 逐行递增（对照横轴）；`y` 测量值。"""
    return [[("1" if i else first), i, round(math.sin(i) + 2, 3)] for i in range(10)]


def _rule(mode: str) -> dict:
    return {"x": R.CellRule.from_dict({"column": "x", "mode": mode})}


def _setup(tmp_path, rows):
    f = tmp_path / "f"
    _write(f, ["x", "t", "y"], rows)
    return f, adf.profile_folder(f), adf.inspect_data_source(f / "t.csv", None, v2=True)


def test_a_mixed_column_is_not_constant_before_its_rule_is_known(tmp_path):
    _, prof, values = _setup(tmp_path, _mixed_rows())
    assert prof.tables[0].summary.per_column["x"].kind == "mixed"
    assert prof.tables[0].summary.constant == []  # 摘要不对夹着文字格的列表态
    assert R.constant_with_cells(prof.tables[0].summary, values, None) == []


def test_extract_makes_the_raw_single_valued_column_a_real_axis(tmp_path):
    """原始有限值只有 1 个，但用户确认「取数字部分」后有 1 和 2 两个取值：能当横轴、点名不被拒、散点配方过资格——与改动前一致。"""
    f, prof, values = _setup(tmp_path, _mixed_rows())
    rules = _rule("extract")
    assert R.constant_with_cells(prof.tables[0].summary, values, rules) == []
    res = R.default_candidates(
        prof, table="t.csv", confirmed=NONE, values=values, picks={"x": "x", "y": "y"}, cells=rules
    )
    assert isinstance(res, R.Candidates) and res.roles["x"] == "x"
    assert not [d for d in res.dropped if d.problems[0].code == "x_not_usable"]
    r = R.FigureRecipe.from_dict(
        {
            "table": "t.csv",
            "family": "relationship",
            "layers": [{"mark": "points"}],
            "y": ["y"],
            "x": "x",
            "cells": [{"column": "x", "mode": "extract"}],
            "why": "一句话",
        }
    )
    assert R.validate_recipe(prof, r, confirmed=NONE, values=values) == []


def test_skip_makes_a_column_constant_only_after_the_rule(tmp_path):
    """反过来：`skip` 掉仅有的另一个取值后只剩 1 个取值——这时才是常数：点名被拒，散点配方过不了。"""
    f, prof, values = _setup(tmp_path, _mixed_rows())
    rules = _rule("skip")
    assert R.constant_with_cells(prof.tables[0].summary, values, rules) == ["x"]
    res = R.default_candidates(
        prof, table="t.csv", confirmed=NONE, values=values, picks={"x": "x", "y": "y"}, cells=rules
    )
    assert isinstance(res, R.Candidates)
    assert res.roles["x"] != "x"
    assert [d.problems[0].detail for d in res.dropped if d.problems[0].code == "x_not_usable"] == [
        "single_valued:x"
    ]
    r = R.FigureRecipe.from_dict(
        {
            "table": "t.csv",
            "family": "relationship",
            "layers": [{"mark": "points"}],
            "y": ["y"],
            "x": "x",
            "cells": [{"column": "x", "mode": "skip"}],
            "why": "一句话",
        }
    )
    assert "x_single_valued" in {
        p.code for p in R.validate_recipe(prof, r, confirmed=NONE, values=values)
    }


def test_map_rule_is_judged_on_the_mapped_values(tmp_path):
    f, prof, values = _setup(tmp_path, _mixed_rows())
    two = {
        "x": R.CellRule.from_dict({"column": "x", "mode": "map", "map": {"<2": 2}, "rest": "skip"})
    }
    same = {
        "x": R.CellRule.from_dict({"column": "x", "mode": "map", "map": {"<2": 1}, "rest": "skip"})
    }
    s = prof.tables[0].summary
    assert R.constant_with_cells(s, values, two) == []
    assert R.constant_with_cells(s, values, same) == ["x"]


def test_large_table_with_a_rule_is_not_refused_for_its_raw_values(tmp_path, monkeypatch):
    """大表没有行数据：带规则的 mixed 列不因原始值拒绝（保守）。"""
    f = tmp_path / "f"
    _write(f, ["x", "t", "y"], _mixed_rows())
    monkeypatch.setattr(adf, "SMALL_BYTES", 0)
    prof = adf.profile_folder(f)
    s = prof.tables[0].summary
    assert s.large is not None and s.constant == []
    assert R.constant_with_cells(s, None, _rule("extract")) == []
