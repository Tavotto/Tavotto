"""整理出来的表漏了原表的数（ADR 0249 修订 2026-12-23）与能照抄的读表语句。

判据的主语：

* **漏了就认得出**：少一整列、少一格、同一个数在别处也有、没有百分比依据却差了 100 倍——报的是原表坐标，不回显数；
* **有意的不误报**：求均值、换单位、取整、只取一块、有依据的百分比写法、申报过丢掉的行、连续编号列；
* **不卡死人**：只退回一次、不占检查次数；再交照样通过；剩下的时间不够就不退回；
* **`read_with`**：`look_table` 给的那一句原样执行，读出的就是它报的列名与行数。
夹具全是合成的小表。
"""

from __future__ import annotations

import csv
import importlib.util
import json
import sys

import pytest

from tavotto.engine import (
    ai_data_layout as L,
    ai_data_prepare_omission as om,
    ai_data_propose as P,
)
from tavotto.engine.agent_runner import prepare_tools
from tests.test_ai_data_prepare import call, dp, drive, turn
from tests.test_ai_data_prepare_reading import project, session
from tests.test_ai_data_prepare_runtime import MOD, two_blocks
from tests.test_ai_data_profile import STYLES, C, make_xlsx
from tests.test_ai_data_xlsx_layers import book

NONE = {"rows_in": 0, "rows_out": 0, "dropped": []}


def grouped():
    """两组各三次重复，中间一列空着：`Gene | WT ×3 |（空）| KO ×3`。"""
    rows = [["Gene", "WT", "", "", "", "KO", "", ""]]
    for k in range(6):
        wt = [round(1.13 + 1.7 * k + 0.31 * j, 3) for j in range(3)]
        ko = [round(40.19 + 2.3 * k + 0.47 * j, 3) for j in range(3)]
        rows.append([f"g{k}", *wt, "", *ko])
    return rows, ("B1:D1", "F1:H1")


def look(tmp_path, rows, out, merges=(), report=NONE):
    src = book(tmp_path, rows, merges)
    dst = tmp_path / "out.csv"
    with open(dst, "w", encoding="utf-8", newline="") as fh:
        csv.writer(fh).writerows(out)
    return om.Watch(str(src)).look(dst, report)


def pick(rows, cols):
    return [["h"] * len(cols)] + [[r[c] for c in cols] for r in rows[1:]]


# --------------------------------------------------------------------------- 认得出
def test_a_whole_column_left_out_is_named_by_its_range(tmp_path):
    rows, merges = grouped()
    m = look(tmp_path, rows, pick(rows, [0, 1, 2, 3, 6, 7]), merges)
    assert (m.count, m.places, m.columns, m.region) == (6, ("F2:F7",), ("F",), "A1:H7")


def test_replicate_numbers_in_a_two_layer_heading_are_names_not_data(tmp_path):
    rows, merges = grouped()
    for k, r in enumerate(rows[1:]):
        r[0] = 2.5 * k + 0.5  # 横轴是数：编号行在这一列空着，规则读法认它是第二层表头
    rows.insert(1, ["", 1, 2, 3, "", 1, 2, 3])
    cols = [0, 1, 2, 3, 5, 6, 7]
    out = [["h"] * len(cols)] + [[r[c] for c in cols] for r in rows[2:]]
    assert look(tmp_path, rows, out, merges) is None
    m = look(tmp_path, rows, [r[:-1] for r in out], merges)
    assert (m.count, m.places) == (6, ("H3:H8",))


def test_long_output_with_a_replicate_number_is_compared_too(tmp_path):
    rows, merges = grouped()
    out = [["gene", "group", "replicate", "value"]]
    for r in rows[1:]:
        out += [[r[0], "WT", j, r[j]] for j in (1, 2, 3)]
        out += [[r[0], "KO", j, r[4 + j]] for j in (1, 2, 3)]
    assert look(tmp_path, rows, out, merges) is None
    m = look(tmp_path, rows, out[:-1], merges)
    assert (m.count, m.places) == (1, ("H7",))


def test_a_value_that_also_stands_elsewhere_is_reported_as_one_of_its_places(tmp_path):
    rows, merges = grouped()
    rows[2][7] = rows[1][5]
    out = pick(rows, [0, 1, 2, 3, 5, 6, 7])
    out[2][6] = ""
    m = look(tmp_path, rows, out, merges)
    assert (m.count, m.places, m.columns) == (1, ("F2 or H3",), ())


# --------------------------------------------------------------------------- 不误报
def test_deliberate_changes_are_not_called_missing(tmp_path):
    rows, merges = grouped()
    full = pick(rows, [0, 1, 2, 3, 5, 6, 7])
    mean = [["g", "wt", "ko"]] + [[r[0], sum(r[1:4]) / 3, sum(r[5:8]) / 3] for r in rows[1:]]
    scaled = [full[0]] + [[r[0], *(v * 60 for v in r[1:])] for r in full[1:]]
    rounded = [full[0]] + [[r[0], *(round(v, 1) for v in r[1:])] for r in full[1:]]
    for name, out in (("full", full), ("mean", mean), ("scaled", scaled), ("rounded", rounded)):
        assert look(tmp_path, rows, out, merges) is None, name


FRACTIONS = [0.29, 0.31, 0.37, 0.41, 0.43, 0.47]


def table(head, values, fmt=False):
    cells = [C("n", v, style=1) if fmt else v for v in values]
    return [["g", head, "b"]] + [[f"g{k}", v, 3.17 + k * 1.3] for k, v in enumerate(cells)]


def compare(tmp_path, head, out_head, change, values=FRACTIONS, fmt=False):
    """`head` 列的数经 `change` 写进输出的 `out_head` 列，别的列照抄。"""
    rows = table(head, values, fmt)
    styles = STYLES.replace('numFmtId="14"', 'numFmtId="10"')
    src = make_xlsx(tmp_path / "p.xlsx", {"Raw": rows}, styles=styles)
    dst = tmp_path / "out.csv"
    with open(dst, "w", encoding="utf-8", newline="") as fh:
        body = [[r[0], change(v), r[2]] for r, v in zip(rows[1:], values)]
        csv.writer(fh).writerows([["g", out_head, "b"], *body])
    return om.Watch(str(src)).look(dst, NONE)


def points(v):
    return f"{v * 100:.6g}"


@pytest.mark.parametrize("head", ["d (nm)", "d_nm", "d / nm", "d", "length (nm), 95% CI (nm)"])
def test_a_hundredfold_change_without_a_percent_basis_is_reported(tmp_path, head):
    """0.29 nm 写成 29 nm：差 100 倍不等于百分比写法。"""
    one = compare(tmp_path, head, head, lambda v: 29 if v == 0.29 else v)
    assert (one.count, one.places) == (1, ("B2",))
    every = compare(tmp_path, head, head, points)
    assert (every.count, every.places) == (6, ("B2:B7",))
    back = compare(tmp_path, head, head, lambda v: v / 100, [29, 31.5, 37, 41, 43, 47])
    assert back.count == 6


@pytest.mark.parametrize(
    ("head", "out_head", "fmt", "change"),
    [
        ("yield", "yield", True, points),  # 百分比格式的格子
        ("yield", "yield", True, lambda v: f"{points(v)}%"),  # 读表模块写进 CSV 的样子
        ("yield", "yield", True, lambda v: v),
        ("volume fraction", "value", False, points),
        ("占比", "数值", False, points),
        ("yield", "Yield (%)", False, points),
        ("yield", "yield_percent", False, points),
        ("yield", "percentage", False, points),
        ("yield", "yield", False, lambda v: f"{points(v)}%"),
    ],
)
def test_percent_is_the_same_number_when_something_says_so(tmp_path, head, out_head, fmt, change):
    assert compare(tmp_path, head, out_head, change, fmt=fmt) is None


@pytest.mark.parametrize("head", ["Yield (%)", "yield_pct", "产率（%）", "wt%"])
def test_a_percent_column_may_become_a_fraction(tmp_path, head):
    values = [29, 31.5, 37, 41, 43, 47]
    assert compare(tmp_path, head, "value", lambda v: v / 100, values) is None
    assert compare(tmp_path, head, "value", points, values).count == 6  # 方向反了


def test_the_original_unit_outranks_a_percent_name_in_the_output(tmp_path):
    assert compare(tmp_path, "d (nm)", "d (%)", points).count == 6
    assert compare(tmp_path, "yield", "rank percentile", points).count == 6


def test_a_percent_cell_does_not_vouch_for_the_other_columns(tmp_path):
    """同一个 0.29 一处是百分比、一处是长度：只有百分比那一处能换写法。"""
    same = [[3.17 + k * 1.3, 51.3 + k * 2.7] for k in range(6)]
    rows = [["g", "yield", "d (nm)", "a", "b"]]
    rows += [[f"g{k}", C("n", v, style=1), v, *same[k]] for k, v in enumerate(FRACTIONS)]
    styles = STYLES.replace('numFmtId="14"', 'numFmtId="10"')
    src = make_xlsx(tmp_path / "p.xlsx", {"Raw": rows}, styles=styles)
    dst = tmp_path / "out.csv"
    for both, lost in ((False, 0), (True, 6)):
        with open(dst, "w", encoding="utf-8", newline="") as fh:
            out = csv.writer(fh)
            out.writerow(rows[0])
            for k, v in enumerate(FRACTIONS):
                out.writerow([f"g{k}", points(v), points(v) if both else v, *same[k]])
        m = om.Watch(str(src)).look(dst, NONE)
        assert (m.count if m else 0) == lost


def test_a_units_row_and_a_long_unit_column_are_a_basis(tmp_path):
    rows = table("yield", FRACTIONS)
    pct = [rows[0], ["", "%", "nm"], *([r[0], r[1] * 100, r[2]] for r in rows[1:])]
    out = [["g", "value"]] + [[r[0], v] for r in pct[2:] for v in (r[1] / 100, r[2])]
    assert look(tmp_path, pct, out) is None
    long = [["g", "value", "unit"]]
    long += [[r[0], v, u] for r in rows[1:] for v, u in ((points(r[1]), "%"), (r[2], "nm"))]
    assert look(tmp_path, rows, long) is None


def test_other_blocks_and_row_numbers_are_left_alone(tmp_path):
    rows = two_blocks()
    assert look(tmp_path, rows, rows[2:8]) is None  # 旁边的统计结论没带走
    numbered = [["no", "a", "b"]] + [[k + 1, 1.37 * k + 9, 2.9 * k + 0.7] for k in range(6)]
    assert look(tmp_path, numbered, pick(numbered, [1, 2])) is None


def test_rows_the_script_declared_as_dropped_are_not_missing(tmp_path):
    rows, merges = grouped()
    out = pick(rows, [0, 1, 2, 3, 5, 6, 7])
    del out[3]
    told = {**NONE, "dropped": [{"reason": "no gene", "count": 1}]}
    assert look(tmp_path, rows, out, merges, told) is None
    assert look(tmp_path, rows, out, merges).count == 6  # 没申报 = 照报


def test_text_tables_and_broken_files_never_raise(tmp_path):
    (tmp_path / "a.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (tmp_path / "bad.xlsx").write_bytes(b"PK\x03\x04 nothing")
    for name in ("a.csv", "bad.xlsx", "none.xlsx"):
        assert om.Watch(str(tmp_path / name)).look(tmp_path / "a.csv", NONE) is None


# --------------------------------------------------------------------------- 检查里怎么用
def script(cols) -> str:
    return f"""\
import csv, json, sys
import {MOD} as tp

with tp.XlsxBook(sys.argv[1]) as book:
    cells = book.read("Raw")
with open(sys.argv[2], "w", encoding="utf-8", newline="") as fh:
    out = csv.writer(fh, lineterminator="\\n")
    out.writerow([f"c{{j}}" for j in {cols!r}])
    out.writerows([r[j] for j in {cols!r}] for r in cells[1:])
n = len(cells) - 1
print(json.dumps({{"rows_in": n, "rows_out": n, "dropped": []}}))
"""


@pytest.fixture
def gproj(tmp_path, monkeypatch):
    rows, merges = grouped()
    return project(tmp_path, monkeypatch, rows, merges)


def test_a_lost_column_is_sent_back_once_without_using_up_a_check(gproj):
    by, hooks = session(gproj)
    assert not by["create_file"].handler({"content": script([0, 1, 2, 3, 6, 7])}).is_error
    first = by["check"].handler({})
    assert first.check_passed is False and "values_missing" in first.content
    assert "F2:F7" in first.content and "40.19" not in first.content
    assert hooks.extras["usage"]()["checks_run"] == 0
    again = by["finish"].handler({"summary": "KO 1 left out on purpose"})  # 有意不要：再交就过
    assert again.completed and hooks.extras["usage"]()["checks_run"] == 1
    assert gproj.cand.extras["missing"].places == ("F2:F7",)
    assert again.completion_text == (
        "KO 1 left out on purpose\n\n6 numbers from the original table are not in the prepared table (F2:F7). "
        "Please check whether you need them."
    )


def test_fixing_the_script_leaves_nothing_to_report(gproj):
    turns = [
        turn(call("create_file", content=script([0, 1, 2, 3, 6, 7]))),
        turn(call("finish", summary="done")),
        turn(
            *[
                call("edit_file", old=a, new=a.replace("3, 6", "3, 5, 6"))
                for a in ("in [0, 1, 2, 3, 6, 7]])", "in [0, 1, 2, 3, 6, 7]] for r")
            ]
        ),
        turn(call("finish", summary="done")),
    ]
    res, events, *_ = drive(gproj, turns)
    assert res.ok, events[-1]
    assert gproj.cand.checked["columns"] == [f"c{j}" for j in (0, 1, 2, 3, 5, 6, 7)]
    assert gproj.cand.extras["missing"] is None
    assert "original table" not in "".join(str(e.get("text", "")) for e in events)


def test_when_time_is_short_the_result_is_kept(gproj):
    hooks = dp.make_hooks(gproj.cand, remaining=lambda: dp.MISSING_RETRY_S)
    gproj.cand.script.write_text(script([0, 1, 2, 3, 6, 7]), encoding="utf-8")
    ok, text = hooks.check()
    assert ok, text
    assert gproj.cand.extras["missing"].count == 6


def test_the_note_follows_the_language_of_the_summary():
    m = om.Missing("Raw", "A1:U27", 24, ("Q3:Q27",), ("Q",))
    want = "原表中有 24 个数未放入整理后的表（Q3:Q27），请核对是否需要。"  # 维护者定稿，一字不改
    assert om.user_note(m, "整理成 25 行。", "zh") == want
    assert om.user_note(m, "整理成 25 列。", "zh-TW").startswith("原表中有 24 個數")
    one = om.Missing("Raw", "A1:C9", 1, ("I2 or O3",), ())
    assert "（I2 或 O3）" in om.user_note(one, "好了", None)
    assert om.user_note(one, "Done.", "zh").startswith("1 number from")
    many = om.Missing("Raw", "A1:C9", 11, ("A1", "B2", "and 9 more"), ())
    assert "（A1、B2 等）" in om.user_note(many, "好了", "zh")


# --------------------------------------------------------------------------- read_with
def run_call(path, expr, tmp_path):
    name, data = dp.runtime_module()
    ns: dict = {}
    (tmp_path / name).write_bytes(data)
    spec = importlib.util.spec_from_file_location("tp_under_test", tmp_path / name)
    tp = importlib.util.module_from_spec(spec)
    sys.modules["tp_under_test"] = tp
    try:
        spec.loader.exec_module(tp)
        ns.update(tp=tp, path=str(path))
        exec(expr, ns)  # noqa: S102 - 自己生成的一句
        assert tp._col_index("Q1") == 16  # `LOOK_UNREAD_HINT` 教的写法
    finally:
        sys.modules.pop("tp_under_test", None)
    return ns["header"], ns["rows"]


def test_the_ready_call_reads_what_look_table_says(tmp_path):
    rows, merges = grouped()
    path = book(tmp_path, rows, merges)
    r = L.table_layout(path, "Raw", module="tp")["reading"]
    assert r["ok"] and r["columns"][1:4] == ["WT · 1", "WT · 2", "WT · 3"]
    header, got = run_call(path, r["read_with"], tmp_path)
    assert header == r["columns"] and len(got) == r["rows"] == 6
    assert "read_with" not in L.table_layout(path, "Raw")["reading"]  # 宿主工具没有读表模块


@pytest.mark.parametrize(
    ("name", "body"),
    [
        ("u16.csv", "time,signal\n0,1.5\n1,2.5\n".encode("utf-16")),
        ("gb.csv", "时间,信号\n0,1.5\n1,2.5\n".encode("gb18030")),
        ("run.xvg", b'@ xaxis label "Time"\n@ s0 legend "E"\n0 1.5\n1 2.5\n'),
        ("run.jsonl", b'{"t": 0, "v": 1.5}\n{"t": 1, "v": 2.5}\n'),
        ("plain.csv", b"time,signal\n0,1.5\n1,2.5\n"),
    ],
)
def test_the_ready_call_runs_for_text_tables(tmp_path, name, body):
    path = tmp_path / name
    path.write_bytes(body)
    r = L._reading(path, None, "tp")
    assert r["ok"]
    header, got = run_call(path, r["read_with"], tmp_path)
    assert header == r["columns"] and len(got) == r["rows"] == 2


def test_a_small_readable_sheet_is_not_called_no_data(tmp_path):
    rows = [["", "Sham", "", "TAC", ""], ["WT", 1.5, 2.5, 3.5, 4.5], ["KO", 5.5, 6.5, 7.5, 8.5]]
    out = L.table_layout(book(tmp_path, rows, ("B1:C1", "D1:E1")), "Raw")
    assert out["reading"]["ok"] and [b["data"] for b in out["blocks"]] == [True]


def test_blocks_carry_their_own_reading_when_the_sheet_has_none(tmp_path):
    rows = [["a", "b", "", "c", "d"]]
    rows += [[k + 0.5, k * 2.5, "", k + 7.5, k * 3.5] for k in range(8)]
    rows += [["", "", "", k + 0.25, k + 0.75] for k in range(4)]
    path = book(tmp_path, rows)
    out = L.table_layout(path, "Raw", module="tp")
    assert out["reading"] == {"ok": False, "code": "data_header_invalid"}
    got = {b["range"]: b["reading"] for b in out["blocks"]}
    assert set(got) == {"A1:B9", "D1:E13"}
    for reading in got.values():
        header, body = run_call(path, reading["read_with"], tmp_path)
        assert header == reading["columns"] and len(body) == reading["rows"]


def test_text_tables_get_a_call_too(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("t;y\n1;2\n2;3\n3;5\n", encoding="utf-8")
    r = L.table_layout(p, module="tp")["reading"]
    header, body = run_call(p, r["read_with"], tmp_path)
    assert header == ["t", "y"] and len(body) == 3


def test_look_table_hands_the_call_to_the_agent(gproj):
    by, hooks = session(gproj)
    seen = json.loads(by["look_table"].handler({"path": "source/data/fig2.xlsx"}).content)
    assert seen["reading"]["read_with"].startswith("header, rows = tp.read_xlsx(path, 'Raw'")
    assert seen["reading"]["next_step"] == prepare_tools.LOOK_READ_HINT
    assert "read_with" in prepare_tools.PREPARE_SYSTEM_PROMPT
    hooks.runtime_module = ""
    seen = json.loads(by["look_table"].handler({"path": "source/data/fig2.xlsx"}).content)
    assert "read_with" not in seen["reading"]


# --------------------------------------------------------------------------- 建议的画法画不出来
def _propose(tmp_path, rows, roles):
    table = tmp_path / "out.csv"
    with open(table, "w", encoding="utf-8", newline="") as fh:
        csv.writer(fh).writerows(rows)
    root = tmp_path / "p"
    root.mkdir()
    facts = {"source_sha256": "0" * 64, "source_bytes": 1, "out_sha256": "0" * 64}
    src = P.PreparedSource(
        session="s", cand_sid="a" * 12, table_path=table, roles=roles, folder_rel="",
        source_rel="x.xlsx", facts={**facts, "script_sha256": "0" * 64}, rounds=1,
    )  # fmt: skip
    return P.propose(
        root, project=str(root), folder=None, render="lazy", understand=False, prepared=src
    )


def test_a_suggestion_that_cannot_be_drawn_falls_back_to_the_rules(tmp_path):
    wide = [["col1", *(f"{g} · {j}" for g in ("Sham", "TAC") for j in range(1, 7))]]
    wide += [[g, *(round(b + 0.37 * j, 2) for j in range(12))] for g, b in (("WT", 9), ("KO", 21))]
    out = _propose(tmp_path, wide, {"x": "col1", "y": wide[0][1:]})
    assert out["kind"] == "candidates", out
    top = next(i for i in out["items"] if i["recommended"])
    assert top["values"]["x"] == "col1" and top["values"]["y"] == wide[0][1:]


def test_a_refused_axis_is_reported_instead_of_pooling_the_samples(tmp_path):
    rows = [["Sample", "Group", "Value"]]
    rows += [
        [s, g, round(b + 0.31 * j, 2)]
        for b, s in enumerate(("m1", "m2", "m3", "m4", "m5", "m6"))
        for g in ("Sham", "TAC")
        for j in range(1)
    ]
    out = _propose(tmp_path, rows, {"x": "Sample", "y": ["Value"], "group": "Group"})
    assert out["kind"] == "nothing"  # 每个编号只有 2 行，仍是编号；退回去会把不同个体并成一组来画
    assert [d["reason_code"] for d in out["dropped"]] == ["x_not_usable"]


def test_a_wide_source_is_not_compared_because_columns_must_be_left_out(tmp_path):
    rows = [["g", *(f"m{k}" for k in range(1, 70))]]
    rows += [[f"g{i}", *(round(k + i * 0.37, 2) for k in range(1, 70))] for i in range(6)]
    assert look(tmp_path, rows, pick(rows, range(60))) is None
