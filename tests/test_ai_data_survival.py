"""生存表：算好的生存率画阶梯线，逐个个体的记录算 Kaplan–Meier（ADR 0178 修订 2026-12-24）。主语：懒模式、只跑规则时数据页的第一张图。"""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_propose as propose_mod,
    ai_data_recipe as recipe_mod,
    ai_data_roles as roles_mod,
    ai_data_template as template_mod,
    ai_history,
)
from tests.test_ai_data_propose import commit, project, propose, put  # noqa: F401

#: 稀疏的生存率表：每行只有一列有值；第 0 行两列都写起点
SPARSE = [
    ["Days elapsed", "WT survival", "KO survival"],
    ["0", "100", "100"],
    ["2", "", "80"],
    ["3", "90", ""],
    ["5", "", "60"],
    ["5", "", "40"],
    ["8", "70", ""],
    ["9", "", "20"],
    ["12", "50", ""],
]
#: 同样只降不升、同样从 1 起的普通衰减曲线：每行每列都有值、没有生存字样
DECAY = [
    ["Time (h)", "Probe A", "Probe B"],
    ["0", "1.0", "1.0"],
    ["1", "0.8", "0.7"],
    ["2", "0.6", "0.5"],
    ["3", "0.5", "0.3"],
    ["4", "0.4", "0.2"],
]


def _write(tmp_path: Path, rows, name="table.csv") -> Path:
    with (tmp_path / name).open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)
    return tmp_path / name


def _values(tmp_path: Path, rows, name="table.csv"):
    return adf.inspect_data_source(_write(tmp_path, rows, name), v2=True)


def _candidates(tmp_path: Path, rows, *, hint=None, picks=None, name="table.csv"):
    values = _values(tmp_path, rows, name)
    res = recipe_mod.default_candidates(
        adf.profile_folder(tmp_path),
        table=name,
        confirmed=recipe_mod.Confirmed(),
        hint=hint,
        values=values,
        picks=picks,
    )
    assert isinstance(res, recipe_mod.Candidates) and res.items, res
    return res, values


def test_a_survival_table_opens_as_a_step_line(tmp_path):
    res, _ = _candidates(tmp_path, SPARSE)
    top = res.items[0]
    assert top.code == "step_line"
    assert [layer.mark for layer in top.recipe.layers] == ["step"]
    assert (top.recipe.x, top.recipe.y) == ("Days elapsed", ("WT survival", "KO survival"))
    assert top.recipe.convention == "survival"
    assert len(res.items) > 1 and res.items[1].code != "step_line"  # 原来的首选留作备选


def test_a_single_survival_curve_opens_as_a_step_line(tmp_path):
    rows = [["天数", "对照组生存率"], ["0", "100"], ["3", "80"], ["6", "55"], ["9", "30"]]
    res, _ = _candidates(tmp_path, rows)
    assert res.items[0].code == "step_line"


@pytest.mark.parametrize(
    "rows",
    [
        DECAY,
        # 只有稀疏的形状、没有生存字样
        [
            ["Time (h)", "A", "B"],
            ["0", "100", "100"],
            ["2", "", "80"],
            ["3", "90", ""],
            ["5", "", "60"],
            ["8", "70", ""],
        ],
        # 上升的一条
        [["Days", "survival A"], ["0", "100"], ["1", "70"], ["2", "80"], ["3", "60"]],
        # 不从满值起
        [["Days", "survival A"], ["0", "60"], ["1", "50"], ["2", "40"], ["3", "30"]],
        # 横轴不是时间
        [["Dose (mg)", "survival A"], ["0", "100"], ["1", "70"], ["2", "50"], ["3", "30"]],
        # 逐个体的事件记录（每个值都是 1）不是算好的生存率
        [["Days", "WT", "KO"], ["1", "1", ""], ["2", "", "1"], ["3", "1", ""], ["4", "", "1"]],
        # survivin 是蛋白
        [["Time (h)", "Survivin"], ["0", "1.0"], ["1", "0.8"], ["2", "0.6"], ["3", "0.5"]],
    ],
    ids=["decay", "sparse-only", "rises", "low-start", "not-time", "events", "survivin"],
)
def test_other_tables_are_not_read_as_survival(tmp_path, rows):
    values = _values(tmp_path, rows)
    assert recipe_mod.survival_columns(values) is None


def test_a_decay_curve_keeps_its_line(tmp_path):
    res, _ = _candidates(tmp_path, DECAY)
    assert all(layer.mark != "step" for item in res.items for layer in item.recipe.layers)
    assert "line" in [layer.mark for layer in res.items[0].recipe.layers]


@pytest.mark.parametrize(
    "asked",
    [{"picks": {"y": "WT survival"}}, {"picks": {"x": "Days elapsed"}}, {"hint": "画 WT survival"}],
)
def test_picked_or_named_columns_are_left_alone(tmp_path, asked):
    res, _ = _candidates(tmp_path, SPARSE, **asked)
    assert "step_line" not in [item.code for item in res.items]


def test_blank_cells_do_not_break_the_steps(tmp_path):
    res, values = _candidates(tmp_path, SPARSE)
    drawn = template_mod.expected_fingerprints(values, res.items[0].recipe)
    by_label = {d["label"]: d["digest"] for d in drawn}
    assert len(by_label) == 2
    for column, (label, digest) in zip(("WT survival", "KO survival"), by_label.items()):
        j = SPARSE[0].index(column)
        own = [(float(r[0]), float(r[j])) for r in SPARSE[1:] if r[j]]
        flat = [v for pair in own for v in pair]
        assert digest == adf.digest(flat, (len(own), 2)), label


def test_the_step_line_renders_and_matches_the_data(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(tmp_path / "config"))
    folder = tmp_path / "project"
    folder.mkdir()
    _write(folder, SPARSE, "survival.csv")
    out = propose_mod.propose(
        folder, project="p", folder="", table="survival.csv", render="lazy", understand=False
    )
    top = out["items"][0]
    assert top["title_code"] == "step_line"
    propose_mod.ensure_thumbnail("p", out["session"], top["id"])  # 真画一次 + 数据指纹对拍


def records(groups: dict[str, list[tuple[int, int]]], x="Days elapsed", echo=0) -> list[list[str]]:
    """逐个个体的记录：`{组: [(时间, 1 事件 / 0 删失)]}`；`echo` = 每组后面再写几行表头。"""
    rows = [[x, *groups]]
    for j, subjects in enumerate(groups.values()):
        for t, event in subjects:
            rows.append([str(t), *[str(event) if i == j else "" for i in range(len(groups))]])
        rows += [[x, *groups]] * echo
    return rows


#: 手算例：6 个个体。t=2 两个事件 → 4/6；t=3 一事件一删失（先算事件）→ 4/6 × 3/4 = 0.5；t=5 事件（在险 2）→ 0.25；t=7 最后一次观察是删失
HAND = [(2, 1), (2, 1), (3, 1), (3, 0), (5, 1), (7, 0)]
OTHER = [(1, 1), (4, 1), (6, 1)]


def test_km_by_hand():
    rows = records({"WT": HAND, "KO": OTHER}, echo=1)
    (times, surv, censor_t, censor_s, n), (ko_t, ko_s, ko_ct, _cs, ko_n) = adf.km_curves(
        rows[0], rows[1:], "Days elapsed", ["WT", "KO"]
    )
    assert (times, n) == ([0.0, 2, 3, 5, 7], 6)
    assert surv == pytest.approx([1, 4 / 6, 0.5, 0.25, 0.25])
    assert censor_t == [3, 7] and censor_s == pytest.approx([0.5, 0.25])
    assert (ko_t, ko_ct, ko_n) == ([0.0, 1, 4, 6], [], 3)
    assert ko_s == pytest.approx([1, 2 / 3, 1 / 3, 0])


@pytest.mark.parametrize(
    "rows",
    [
        records({"Survival WT": HAND, "Survival KO": OTHER}),
        records({"Survival WT": HAND}, x="Time (d)"),
    ],
    ids=["two-groups", "one-group"],
)
def test_subject_records_open_as_survival_curves(tmp_path, rows):
    res, _ = _candidates(tmp_path, rows)
    top = res.items[0]
    assert (top.code, top.recipe.convention) == ("km_curve", "kaplan_meier")
    assert top.recipe.y == tuple(rows[0][1:])


@pytest.mark.parametrize(
    "rows",
    [
        # 剂量 / 应答各一列、每行两列都有值的普通 0/1 应答表
        [["Days elapsed", "dose", "response"], *[[str(i), "1", str(i % 2)] for i in range(8)]],
        records({"WT": HAND}, x="Time (h)"),  # 没有生存证据
        records({"WT": [(1, 1), (2, 1)]}),  # 不足 3 个个体
        records({"WT": [(1, 0), (2, 0), (3, 0)]}),  # 一个事件也没有
        records({"WT": [(1, 1), (2, 2), (3, 1)]}),  # 不是 0 / 1
        records({"WT": [(-1, 1), (2, 1), (3, 1)]}),  # 负时间
        [*records({"WT": HAND}), ["note", ""]],  # 别的行不悄悄丢
    ],
    ids=["response", "no-evidence", "few", "no-event", "not-01", "negative", "stray-row"],
)
def test_other_zero_one_tables_are_not_read_as_survival_records(tmp_path, rows):
    assert recipe_mod.event_table(_values(tmp_path, rows)) is None


def test_a_picked_column_turns_the_estimate_off(tmp_path):
    res, _ = _candidates(tmp_path, records({"WT": HAND, "KO": OTHER}), picks={"y": "WT"})
    assert "km_curve" not in [item.code for item in res.items]


def test_repeated_header_rows_are_reported_and_the_figure_lands(project):  # noqa: F811
    _, client, figs, _ = project
    put(figs, "data/survival.csv", records({"WT": HAND, "KO": OTHER}, echo=1))
    out = propose(client, render="lazy").get_json()
    top = out["items"][0]
    assert top["title_code"] == "km_curve", out
    assert top["unplotted"]["count"] == 2
    assert (top["facts"]["drawn"], top["facts"]["groups"]) == (9, 2)
    assert (top["facts"]["n_min"], top["facts"]["n_max"]) == (3, 6)
    assert "x_basis" not in out["roles"]
    done = commit(client, out["session"], top["id"]).get_json()
    assert done["task"]["outcome"] == "completed", done
    assert {r["reason"] for r in done["unplotted"]["rows"]} == {"header_repeated"}
    script = (figs / "data").rglob("*.py")
    text = "".join(p.read_text(encoding="utf-8") for p in script if "tavotto_plot" not in p.name)
    assert "km_curves(header, rows, X, YS)" in text and "Survival probability" in text
    assert ai_history.get(done["task"]["task_id"])


#: 逐个个体的事件记录：每行一个个体，1 = 事件、0 = 删失
RECORDS = [
    ["Days elapsed", "WT survival", "KO survival"],
    *[
        [str(3 + 2 * i), *(("1", "") if i % 2 else ("", "0" if i % 6 == 0 else "1"))]
        for i in range(24)
    ],
]


@pytest.mark.parametrize(("rows", "code"), [(SPARSE, "step_line"), (RECORDS, "km_curve")])
def test_a_suggestion_from_the_model_does_not_replace_the_survival_figure(tmp_path, rows, code):
    """「读懂数据」说「首列是时间、其余是测量值」没有错，但照它套用就只剩把 0 / 1 连起来的折线；建议套用之后再出候选，首选仍是生存图。"""
    res, values = _candidates(tmp_path, rows)
    assert res.items[0].code == code
    entry = adf.profile_folder(tmp_path).tables[0]
    head = rows[0]
    cols = [{"name": c, "role": "measure" if k else "time"} for k, c in enumerate(head)]
    shape = roles_mod.validate_roles_shape(
        {"columns": cols, "picks": {"x": head[0], "y": head[1:], "group": "none"}, "cells": []}
    )
    got = roles_mod.derive(entry, values, roles_mod.Judgement(shape), None)
    assert got.picks == {}
    again, _ = _candidates(tmp_path, rows, picks=got.picks)
    assert again.items[0].code == code


def test_a_column_the_user_picked_still_replaces_it(tmp_path):
    values = _values(tmp_path, RECORDS)
    entry = adf.profile_folder(tmp_path).tables[0]
    assert recipe_mod.named_figure(entry, values, None, {})
    assert not recipe_mod.named_figure(entry, values, None, {"y": "WT survival"})


MONITOR = [["Days elapsed", "Alarm active"], *[[str(d), str((d + 1) % 2)] for d in range(1, 7)]]


@pytest.mark.parametrize(
    "rows",
    [
        MONITOR,
        # 两台设备分开写、各自逐日记录
        *(
            records({"Pump A": [(d, d % 2) for d in days], "Pump B": [(d, 1) for d in range(1, 7)]})
            for days in ([1, 2, 3, 4, 5, 6], [1, 3, 4, 5, 6], [1, 3, 2, 4, 5, 6])
        ),
        records({"WT": HAND, "KO": OTHER}),  # 组名是基因型也说明不了：没有写明在记生存
    ],
    ids=["one-device", "two-devices", "a-day-missing", "two-rows-swapped", "unnamed-groups"],
)
def test_a_daily_status_log_is_not_opened_as_survival(tmp_path, rows):
    """只有 `Days elapsed` 和 0 / 1，说明不了每行是一个个体，时间缺一天、换两行次序也一样：首选不是生存曲线，但仍可以选（AI 读过列之后也还在）。"""
    res, values = _candidates(tmp_path, rows)
    codes = [item.code for item in res.items]
    assert codes[0] != "km_curve" and codes[1] == "km_curve"
    entry = adf.profile_folder(tmp_path).tables[0]
    head = rows[0]
    cols = [{"name": c, "role": "measure" if k else "time"} for k, c in enumerate(head)]
    shape = roles_mod.validate_roles_shape(
        {"columns": cols, "picks": {"x": head[0], "y": head[1:], "group": "none"}, "cells": []}
    )
    got = roles_mod.derive(entry, values, roles_mod.Judgement(shape), None)
    again, _ = _candidates(tmp_path, rows, picks=got.picks)
    assert "km_curve" in [item.code for item in again.items]


@pytest.mark.parametrize(
    "title, sure",
    [("Lifespan of flies", True), ("果蝇寿命", True), ("Pump status log", False)],
)
@pytest.mark.parametrize("suffix", ["csv", "xlsx"])
def test_the_title_above_the_header_can_say_it_is_survival(tmp_path, title, sure, suffix):
    rows = [[title], ["2026-12-26"], *records({"WT": HAND, "KO": OTHER})]
    path = tmp_path / f"t.{suffix}"
    if suffix == "csv":
        _write(tmp_path, rows, path.name)
    else:
        openpyxl = pytest.importorskip("openpyxl")
        book = openpyxl.Workbook()
        for row in rows:
            book.active.append([int(c) if c.isdigit() else c or None for c in row])
        book.save(path)
    values = adf.inspect_data_source(path, v2=True)
    assert values.columns == ["Days elapsed", "WT", "KO"]
    assert recipe_mod.event_table(values) and recipe_mod.event_table_sure(values) is sure


@pytest.mark.parametrize("title, found", [("Lifespan of flies", True), ("Pump status log", False)])
def test_a_plain_time_column_needs_the_title_to_say_so(tmp_path, title, found):
    """时间列只叫 `Time (d)`：标题写明寿命就认得、排第一；没写明就完全不认。"""
    rows = [[title], ["2026-12-26"], *records({"WT": HAND, "KO": OTHER}, x="Time (d)")]
    res, values = _candidates(tmp_path, rows)
    assert values.columns == ["Time (d)", "WT", "KO"]
    codes = [item.code for item in res.items]
    assert (codes[0] == "km_curve") is found and ("km_curve" in codes) is found


def test_a_neighbouring_title_does_not_count(tmp_path):
    """点名了一块时，只看这一块那几列上方的字：旁边那张表的「寿命」不是这张的依据。"""
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    sheet = book.active
    sheet["A1"], sheet["F1"] = "Pump status log", "Lifespan of flies"
    for i, row in enumerate(records({"WT": HAND, "KO": OTHER}), 3):
        for c0 in (1, 6):
            for j, cell in enumerate(row):
                sheet.cell(i, c0 + j, int(cell) if cell.isdigit() else cell or None)
    book.save(tmp_path / "t.xlsx")
    sure = [
        recipe_mod.event_table_sure(
            adf.inspect_data_source(tmp_path / "t.xlsx", v2=True, region=region)
        )
        for region in ("A3:C12", "F3:H12")
    ]
    assert sure == [False, True]


def test_the_same_numbers_named_survival_open_as_survival(tmp_path):
    res, _ = _candidates(tmp_path, [["Days elapsed", "Survival event"], *MONITOR[1:]])
    assert res.items[0].code == "km_curve"


def test_a_group_with_only_censored_subjects_stays_at_one(tmp_path):
    rows = records({"Survival A": [(1, 0), (3, 1), (5, 1)], "Survival B": [(2, 0), (4, 0), (6, 0)]})
    res, values = _candidates(tmp_path, rows)
    assert res.items[0].code == "km_curve"
    _a, (times, surv, censor_t, _cs, n) = adf.km_curves(
        values.columns, values.rows, "Days elapsed", ["Survival A", "Survival B"]
    )
    assert (times, surv, censor_t, n) == ([0.0, 2, 4, 6], [1.0] * 4, [2, 4, 6], 3)
