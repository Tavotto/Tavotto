"""组名下面还有一行数字水平（时间点、剂量）的表，和行首写着「第几次重复」的表（ADR 0178 修订 2026-12-25 二）。
那一行数字不许当成一次观测画进图里；每行只是一次重复时，不拿第一组的数值当横轴。"""

from __future__ import annotations

import pytest

from tavotto.engine import (
    ai_data_conventions as C,
    ai_data_figure as adf,
    ai_data_levels as V,
    ai_data_overview as O,
    ai_data_propose as P,
    ai_data_recipe as R,
)
from test_ai_data_profile import make_xlsx

ROWS = [
    [4.8, 14.4, 15.1, 0.2, 1.9, -3.0],
    [1.4, 3.5, 19.5, 2.3, -0.8, -3.1],
    [1.0, 9.4, 0.3, 0.1, -2.4, -3.5],
    [3.9, 7.7, 12.6, -1.2, 0.6, -0.4],
    [2.2, 11.9, 17.0, 1.1, -1.5, 2.8],
]
HEADS = ["KPWT (hpi)", "", "", "PBS (hpi)", "", ""]
LEVELS = [24, 48, 72, 24, 48, 72]


def _read(tmp_path, rows):
    return adf.inspect_data_source(make_xlsx(tmp_path / "t.xlsx", {"S": rows}), v2=True)


def _top(tmp_path, rows):
    make_xlsx(tmp_path / "t.xlsx", {"S": rows})
    got = P.propose(
        tmp_path, project="p", folder="", table="t.xlsx", render="lazy", understand=False
    )
    return got["items"][0]


def test_the_row_of_levels_is_part_of_the_header(tmp_path):
    s = _read(tmp_path, [HEADS, LEVELS, *ROWS])
    assert s.columns == [
        *[f"KPWT (hpi) · {n}" for n in (24, 48, 72)],
        *[f"PBS (hpi) · {n}" for n in (24, 48, 72)],
    ]
    assert len(s.rows) == len(ROWS) and s.rows[0][0] == "4.8"


def test_each_column_is_then_compared_as_a_group(tmp_path):
    top = _top(tmp_path, [HEADS, LEVELS, *ROWS])
    assert top["title_code"] in ("points_mean", "box_points", "violin_points")
    assert len(top["values"]["y"]) == 6 and not top["values"].get("x")


@pytest.mark.parametrize(
    ("above", "row", "body"),
    [
        (HEADS, [24, 48, 72, 24, 48, 96], ROWS),  # 两组的数不一样：可能就是数据
        (HEADS, [24, 72, 48, 24, 72, 48], ROWS),  # 不是从小到大
        (["Dose", "", ""], [1.5, 2.5, 4.0], [[3, 1, 2]]),  # 只有一个组名：无从对照
        (["ID", "A", "", "B", ""], [7, 24, 48, 24, 48], [[8, 3, 1, 2, 5]]),  # 编号列在这一行也有数
    ],
)
def test_a_row_that_may_be_data_stays_data(above, row, body):
    text = [[str(c) for c in r] for r in (above, row, *body)]
    assert adf._level_row(text[0], text[1], text[2:]) == "data"


# ---- 两组首轮观测碰巧相同（外部 QA 2026-12-25）：不许删掉一轮，也不许把时间点画成测量值
RA = [
    [0.11, 0.22, 0.33, 0.15, 0.26, 0.32],
    [0.15, 0.23, 0.37, 0.16, 0.28, 0.35],
    [0.19, 0.25, 0.41, 0.18, 0.30, 0.39],
    [0.21, 0.27, 0.45, 0.20, 0.32, 0.43],
    [0.24, 0.31, 0.48, 0.22, 0.34, 0.46],
]
SAME = [0.12, 0.18, 0.29] * 2
NM = ("Cu18-treated Ra (nm)", "Control Ra (nm)")
HOURS = ("Cu18-treated (h)", "Control (h)")
EVEN = [0.1, 0.2, 0.3] * 2


def _book(tmp_path, names, rows):
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "S"
    ws.append([names[0], None, None, names[1], None, None])
    ws.merge_cells("A1:C1")
    ws.merge_cells("D1:F1")
    for r in rows:
        ws.append(r)
    wb.save(tmp_path / "t.xlsx")
    return tmp_path / "t.xlsx"


@pytest.mark.parametrize("selected", [False, True])
@pytest.mark.parametrize(
    ("names", "rows", "kept", "column"),
    [
        (NM, [SAME, *RA], 6, "Cu18-treated Ra (nm) · 1"),
        (NM, [[0.12, 0.18, 0.29, 0.13, 0.18, 0.29], *RA], 6, "Cu18-treated Ra (nm) · 1"),
        (HOURS, [LEVELS, *RA], 5, "Cu18-treated (h) · 24"),
        (HOURS, [LEVELS, SAME, *RA], 6, "Cu18-treated (h) · 24"),
        (("Cu18", "Control"), [LEVELS, SAME, *RA], 6, "Cu18 · 24"),
    ],
    ids=["same-first-round", "one-cell-apart", "hours", "hours-then-same", "no-unit"],
)
def test_a_round_is_never_lost_and_a_level_never_plotted(
    tmp_path, names, rows, kept, column, selected
):
    p = _book(tmp_path, names, rows)
    region = f"A1:F{len(rows) + 1}" if selected else None
    s = adf.inspect_data_source(p, v2=True, region=region)
    assert (len(s.rows), s.columns[0]) == (kept, column)
    assert not {"24", "48", "72"} & {c for r in s.rows for c in r}
    again = adf.inspect_data_source(p, v2=True, region=region, header_row=s.header_line)
    assert (again.rows, again.columns) == (s.rows, s.columns), "按记下的行号重读是同一张表"


@pytest.mark.parametrize("region", [None, "A1:F7"])
def test_when_unsure_the_user_points_at_the_header_row(tmp_path, region):
    """首轮碰巧等差：可能是水平也可能是观测。不替用户选；点哪一行就按哪一行读，一路带到生成的脚本。"""
    p = _book(tmp_path, NM, [EVEN, *RA])
    with pytest.raises(adf.LevelRowUnsure):
        adf.inspect_data_source(p, v2=True, region=region)
    ov = O.overview(tmp_path, "t.xlsx", sheet="S", region=region)
    assert ov["status"] == "unreadable" and [x["line"] for x in ov["raw_lines"]][:2] == [1, 2]
    assert "grid" not in ov and "blocks" not in ov
    assert adf.xlsx_sheets(p, counts=True)[0]["status"] == "ok", "清单里不写「无法读取」"
    for line, kept, leaf in ((1, 6, "1"), (2, 5, "0.1")):
        ov = O.overview(tmp_path, "t.xlsx", sheet="S", region=region, header_row=line)
        assert (ov["status"], ov["rows"], ov["header_row"]) == ("ok", kept, line)
        got = P.propose(
            tmp_path, project="p", folder=None, table="t.xlsx", sheet="S", region=region,
            header_rows={"t.xlsx": line}, render="lazy", understand=False,
        )  # fmt: skip
        while got["kind"] == "ask":
            pytest.fail(str(got))
        assert got["header_row"] == line
        assert got["items"][0]["title_code"] in ("points_mean", "box_points"), got["items"][0]
        sess = P.get_session("p", got["session"])
        item = sess.items[got["items"][0]["id"]]
        folder = next(sess.dir.rglob(f"{item.stem}.py")).parent
        script = (folder / f"{item.stem}.py").read_text("utf-8")
        assert f"Cu18-treated Ra (nm) · {leaf}'" in script
        values = P.adf.inspect_data_source(p, v2=True, region=region, header_row=sess.header_line)
        assert len(values.rows) == kept


@pytest.mark.parametrize(
    ("cols", "merged"),
    [
        (["A · 0.1", "A · 0.2", "B · 0.1", "B · 0.2"], False),
        (["A · 1.1", "A · 1.2", "B · 1.1", "B · 1.2"], False),
        (["Dose 0.1", "Dose 0.2", "Ctrl 0.1", "Ctrl 0.2"], False),
        (["A · 1", "A · 2", "B · 1", "B · 2"], True),
        (["S1.1", "S1.2", "S2.1", "S2.2"], True),  # 样品.重复
    ],
)
def test_a_decimal_level_is_not_a_replicate_number(tmp_path, cols, merged):
    """0.1 / 0.2 是两个剂量，不是「0.」的第 1、2 次重复：合并会把不同剂量混成一组。"""
    rows = [",".join(cols)] + [
        f"{1 + i / 10},{1.1 + i / 10},{1.2 + i / 10},{1.3 + i / 10}" for i in range(6)
    ]
    (tmp_path / "d.csv").write_text("\n".join(rows), "utf-8")
    s = adf.inspect_data_source(tmp_path / "d.csv", v2=True)
    assert (R.replicate_columns(s) is not None) is merged


@pytest.mark.parametrize(
    ("names", "levels", "body", "want"),
    [
        (("A", "B"), (0.12, 0.18, 0.29), (0.11, 0.2, 0.48), "data"),
        (("A", "B"), (24, 48, 72), (0.1, 0.3), "header"),
        (("A", "B"), (0, 24, 48, 72), (0.1, 0.3), "header"),  # 0 是对照，不拿来判范围
        (
            ("A (h)", "B (h)"),
            (24, 48, 72),
            (20.5, 60.1, 80.2),
            "header",
        ),  # 落在范围里，但写明了小时
        (("A", "B"), (24, 48, 72), (20.5, 60.1, 80.2), "unsure"),
        (("A", "B"), (2.0, 4.0, 6.0), (1.5, 3.9, 6.1), "unsure"),  # Excel 去掉了小数：可能是观测
        (("A (h)", "B (h)"), (2.1, 3.3, 5.2), (2.0, 3.5, 5.5), "unsure"),  # 量的就是小时
        (("Depth (mm)", "B (mm)"), (2.1, 3.3, 5.2), (2.0, 3.5, 5.5), "data"),
        (("A", "B"), (2.12, 2.18, 2.29), (0.11, 0.48), "unsure"),  # 只是第一轮偏大
        (("Dose A", "Dose B"), (0.1, 0.3, 1), (0.2, 0.7, 1.4), "header"),
        (("A", "B"), (24, 48, 72), (), "unsure"),
    ],
)
def test_which_evidence_makes_a_level(names, levels, body, want):
    assert V.judge(names, levels, body) == want


def test_replicate_labels_mean_the_rows_are_only_samples(tmp_path):
    rows = [
        ["", "Cre-", "Tet tcKO"],
        ["Replicate 1", 21, 30.7],
        ["Replicate 2", 21.3, 41.7],
        ["Replicate 3", 14.7, 32.3],
    ]
    top = _top(tmp_path, rows)
    assert top["title_code"] == "points_mean" and top["values"]["y"] == ["Cre-", "Tet tcKO"]


@pytest.mark.parametrize(
    ("cells", "want"),
    [
        (["Replicate 1", "Replicate 2"], True),
        (["Bio rep 1", "Bio rep 2", "Bio rep 3"], True),
        (["重复1", "重复2"], True),
        (["n = 1", "n = 2"], True),
        (["Sample 1", "Sample 2"], False),  # 可能正是要比较的样品
        (["Day 1", "Day 2"], False),
        (["Replicate 2", "Replicate 1"], False),
        (["Reporter 1", "Reporter 2"], False),
    ],
)
def test_which_row_labels_only_number_the_replicates(cells, want):
    assert C.nth_rows(cells) is want


def test_replicate_numbers_are_still_not_levels():
    cols = [f"{g} · {k}" for g in ("Sham", "TAC") for k in (1, 2, 3)]
    assert C.two_factors(cols) is None and not C.level_grid(cols)
    assert C.level_grid([f"{g} · {k}" for g in ("Sham", "TAC") for k in (0, 10, 50)])
