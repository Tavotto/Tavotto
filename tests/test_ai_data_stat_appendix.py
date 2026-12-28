"""只有统计附表可与原始观测分开。另一组观测、无法解释的数字和选择的区域都要保留。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_layout as layout
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_profile import make_xlsx

RAW = [["North", "South", "West"], [7, 12, 9], [9, 10, 11], [8, 11, 10]]
STATS = [["Mean", 8, 11, 10], ["Std. Deviation", 1, 1, 1], ["n", 3, 3, 3]]
PAIRS = [["A vs B", None, 0.01], ["AvsC", None, 0.5]]
REPORT = [
    ["Tukey's multiple comparisons test", "Mean Diff.", "Adjusted\u00a0P Value", "DF"],
    [],
    ["A vs B", -3, 0.05, 6],
    ["A vs C", -2, 0.2, 6],
    ["B vs C", 1, 0.5, 6],
]


def below(stats):
    return [["Velocity (m/s)"], *[[None, *row] for row in RAW], [], *stats]


def beside(report):
    return [r + [None] * (4 - len(r)) + s for r, s in zip([*RAW, []], report, strict=True)]


@pytest.mark.parametrize(
    "rows,region", [(below(STATS), "B2:D5"), (RAW + PAIRS, "A1:C4"), (beside(REPORT), "A1:C4")]
)
def test_observations_reread_with_exact_bounds(tmp_path, rows, region):
    p = make_xlsx(tmp_path / "raw.xlsx", {"run": rows})
    s = adf.inspect_data_source(p, v2=True)
    assert s.region == region and s.columns == RAW[0]
    assert s.rows == [list(map(str, r)) for r in RAW[1:]]
    assert region in layout._call(s, p, "rt")
    again = adf.inspect_data_source(p, v2=True, header_row=s.header_line)
    assert (again.region, again.columns, again.rows) == (region, s.columns, s.rows)


@pytest.mark.parametrize(
    "other",
    [
        below([*STATS[:2], ["Repeat", 2, 2, 3]]),
        below([r[:-1] for r in STATS]),
        below(STATS) + [[], *RAW],
        beside([["Response", "Mean", "P Value", "DF"], *REPORT[1:]]),
        beside([*REPORT[:-1], ["B vs C", 1, 8, 6]]),
    ],
)
def test_second_measurement_table_is_not_discarded(tmp_path, other):
    p = make_xlsx(tmp_path / "tables.xlsx", {"run": other})
    with adf.xlsxread.XlsxBook(p) as book:
        assert adf.xlsx_region(book.read(0), book.row_numbers, book.merges) is None


@pytest.mark.parametrize(
    "tail",
    [
        PAIRS[:1],
        PAIRS[:1] * 2,
        [*PAIRS, ["X vs Y", None, 0.3]],
        [*PAIRS, ["BvsC", 0.1, 0.3]],
        [*PAIRS, ["BvsC", None, 1.2]],
        [*PAIRS, ["BvsC", 0.3]],
        [*PAIRS, [1, 2, 3]],
    ],
)
def test_ambiguous_tail_is_kept(tmp_path, tail):
    p = make_xlsx(tmp_path / "mixed.xlsx", {"run": RAW + tail})
    s = adf.inspect_data_source(p, v2=True)
    assert s.region is None and len(s.rows) == len(RAW) - 1 + len(tail)


def test_explicit_region_wins(tmp_path):
    p = make_xlsx(tmp_path / "pairs.xlsx", {"run": RAW + PAIRS})
    for s in (adf.inspect_data_source(p, v2=True, region="A1:C6"), adf.inspect_data_source(p)):
        assert len(s.rows) == 5


@pytest.mark.parametrize(
    "rows,region", [(below(STATS), "B2:D5"), (RAW + PAIRS, "A1:C4"), (beside(REPORT), "A1:C4")]
)
def test_a_group_report_precludes_a_fit_between_the_columns(tmp_path, rows, region):
    path = make_xlsx(tmp_path / "raw.xlsx", {"run": rows})
    items = _proposed_items(tmp_path)
    assert items[0]["values"]["stack"] == RAW[0]
    assert not any("reading" in i for i in items)
    assert all(i["values"]["stack"] == RAW[0] for i in items)
    s = adf.inspect_data_source(path, v2=True)
    assert s.group_report
    assert adf.inspect_data_source(path, v2=True, header_row=s.header_line).group_report
    assert "group_report" not in s.to_dict()
    # 只框选原始观测时，不用框外的附表推断组名。点名两列作图也照办。
    assert not adf.inspect_data_source(path, region=region, v2=True).group_report
    manual = _proposed_items(tmp_path, answers={"x": "West", "y": "North"})
    assert manual[0]["values"]["x"] == "West" and manual[0]["values"]["y"] == ["North"]


def test_a_region_or_a_caption_alone_is_not_a_statistical_report(tmp_path):
    path = make_xlsx(tmp_path / "raw.xlsx", {"run": below([["Group comparison"]])})
    s = adf.inspect_data_source(path, v2=True, region="B2:D5")
    assert not s.group_report
    items = _proposed_items(tmp_path, table=path.name, sheet=s.sheet, region=s.region)
    assert items[0]["values"]["stack"] == RAW[0]
    assert {i["reading"]["code"] for i in items if "reading" in i} == {"columns", "first_result"}


def test_summary_in_the_same_table_does_not_turn_into_a_predictor(tmp_path):
    path = tmp_path / "raw.csv"
    rows = [["Statistic", *RAW[0]], *[["", *r] for r in RAW[1:]], *STATS]
    path.write_text("\n".join(",".join(map(str, r)) for r in rows), encoding="utf-8")
    s = adf.inspect_data_source(path, v2=True)
    assert s.stat_rows and not s.group_report
    items = _proposed_items(tmp_path)
    assert items[0]["values"]["stack"] == RAW[0]
    assert not any("reading" in i for i in items)
