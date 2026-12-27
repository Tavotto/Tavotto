# ruff: noqa: F811 - project 是测试夹具
"""同一页中各带标题的测量面板。判断可选范围、原值与单位，也检查坐标和测量条件不能互换。"""

from __future__ import annotations

import ast

import pytest

from tavotto.engine import ai_data_layout as layout, ai_data_propose as proposal
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book, read

SPANS = ("A1:B1", "D1:E1", "G1:H1")


def strata():
    data = [(2.3, 4.1), (1.6, 3.8), (2.0, 2.7), (1.7, 3.9), (1.9, 4.3), (2.5, 3.7)]
    return [
        [
            "Outer (µm)",
            None,
            None,
            "Inner (µm)",
            None,
            None,
            "Outer / Inner",
            None,
            None,
            "P value",
        ],
        ["4 h", "24 h", None, "4 h", "24 h", None, "4 h", "24 h", None, 0.04],
        *[[a, b, None, b, a, None, a / b, b / a] for a, b in data],
    ]


def traces():
    return [
        [None, "Figure 2A", None, None, None, None, "Figure 2B"],
        [None, "Series A", None, None, None, None, "Series B"],
        [None, "Time (s)", "Signal (mV)", None, None, None, "Time (s)", "Signal (mV)"],
        [None, None, "Slow", "Fast", None, None, None, "Slow", "Fast"],
        *[
            [None, i, i**2 + 1, 2 * i + 1, None, None, i / 2, 3 * i + 1, i**2 + 4]
            for i in range(1, 9)
        ],
    ]


TRACE_MERGES = ("B2:D2", "G2:I2", "C3:D3", "H3:I3")


def test_choices_have_their_own_titles_with_no_p_values_or_extra_columns(tmp_path):
    p = book(tmp_path, strata(), SPANS)
    choices = layout.data_blocks(p, "Raw")
    assert [(q["region"], q["title"], q["width"], q["rows"]) for q in choices] == [
        ("A1:B8", "Outer (µm)", 2, 6),
        ("D1:E8", "Inner (µm)", 2, 6),
        ("G1:H8", "Outer / Inner", 2, 6),
    ]
    assert all(q["columns"] == ["4 h", "24 h"] for q in choices)
    small = layout.table_layout(p, "Raw", window="C1:F3")
    assert [b["range"] for b in small["blocks"] if b["data"]] == [q["region"] for q in choices]
    assert not small["reading"]["ok"]


def test_numbered_charts_keep_their_own_coordinate_columns(tmp_path):
    p = book(tmp_path, traces(), TRACE_MERGES)
    choices = layout.data_blocks(p, "Raw")
    assert [(q["region"], q["title"]) for q in choices] == [
        ("B1:D12", "Figure 2A · Series A"),
        ("G1:I12", "Figure 2B · Series B"),
    ]
    for i, q in enumerate(choices):
        s = read(p, region=q["region"])
        assert q["columns"] == s.columns == ["Time (s)", "Signal (mV) · Slow", "Signal (mV) · Fast"]
        assert s.header_line == 3 and len(s.rows) == 8
        assert float(s.rows[0][0]) == 1 / (i + 1)
        first = _proposed_items(tmp_path, table=p.name, sheet="Raw", region=q["region"])[0]
        assert first["values"]["x"] == s.columns[0] and first["values"]["y"] == s.columns[1:]


@pytest.mark.parametrize(
    "index,column,value",
    [(0, 3, "Outer (µm)"), (1, 4, "48 h"), (5, 2, 0), (3, 5, "note"), (0, 3, ""), (0, 3, 17)],
)
def test_no_splitting_on_conflicting_titles_conditions_or_gutters(tmp_path, index, column, value):
    data = strata()
    data[index][column] = value
    p = book(tmp_path, data, SPANS)
    assert not layout.data_blocks(p, "Raw")


@pytest.mark.parametrize("merges", [SPANS[:2], ("A1:H1",), ()])
def test_each_title_must_span_exactly_one_panel(tmp_path, merges):
    p = book(tmp_path, strata(), merges)
    assert not layout.data_blocks(p, "Raw")


def test_stack_by_time_keeps_measurement_title_and_all_source_cells(project, tmp_path, monkeypatch):
    _m, client, figs, _s = project
    d = figs / "data"
    d.mkdir(exist_ok=True)
    rows = strata()
    p = book(d, rows, SPANS)
    serial = p.read_bytes()
    s = read(p, region="D1:E8")
    assert s.sections == "visits" and s.header_line == 2 and s.row_numbers == list(range(3, 9))
    assert s.section_details == ("Inner (µm)", "4 h", "24 h")
    assert [[float(v) for v in row] for row in s.rows] == [r[3:5] for r in rows[2:]]
    mod = runtime(tmp_path, monkeypatch)
    assert mod.read_sections_xlsx(p, "Raw", s.sections, s.section_details, s.region) == (
        s.columns,
        s.rows,
    )
    base = dict(table=p.name, sheet="Raw", region=s.region, render="lazy", understand=False)
    res = propose(client, **base).get_json()
    first = res["items"][0]
    assert first["title_code"] == "points_mean"
    assert all(v["values"]["family"] in ("comparison", "distribution") for v in res["items"])
    assert first["values"]["y"] == s.columns
    assert commit(client, res["session"], first["id"]).get_json()["data_check"] != "mismatch"
    assert p.read_bytes() == serial


@pytest.mark.parametrize("times", [("1 hpf", "7 hpf"), ("12 hAPF", "18 hAPF"), ("4 min", "30 min")])
def test_quantity_is_the_y_title_and_users_can_still_choose_both_axes(tmp_path, times):
    rows = strata()
    rows[1][0:2] = times
    path = book(tmp_path, rows, SPANS)
    opts = dict(
        project="p",
        folder=None,
        table=path.name,
        sheet="Raw",
        region="A1:B8",
        render="lazy",
        understand=False,
    )
    out = proposal.propose(tmp_path, **opts)
    try:
        first = out["items"][0]
        session, item = proposal.get_item("p", out["session"], first["id"])
        script = session.dir / "tavotto_figures" / (item.stem + ".py")
        labels = [
            ast.literal_eval(node.value)
            for node in ast.parse(script.read_text(encoding="utf8")).body
            if isinstance(node, ast.Assign)
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == "YLABEL"
        ]
        assert labels == ["Outer (µm)"]
        assert tuple(item.recipe.stack) == times and not item.recipe.paired
    finally:
        proposal.discard("p", out["session"])
    selected = _proposed_items(
        tmp_path,
        table=path.name,
        sheet="Raw",
        region="A1:B8",
        answers={"x": times[0], "y": times[1]},
    )
    assert selected[0]["values"]["x"] == times[0] and selected[0]["values"]["y"] == [times[1]]


@pytest.mark.parametrize(
    "times",
    [
        ("5 h", "30 min"),
        ("8 h", "4 h"),
        ("2 mm", "4 mm"),
        ("16 h", "16 hAPF"),
        ("Time", "Signal"),
        ("4 h", "4.0 h"),
    ],
)
def test_mixed_dates_or_quantities_do_not_create_visits(tmp_path, times):
    rows = strata()
    rows[1][:2] = times
    p = book(tmp_path, rows, SPANS)
    assert read(p, region="A1:B8").sections != "visits"


def test_stale_caption_times_and_partial_selection_do_not_lend_their_labels(tmp_path, monkeypatch):
    rows = strata()
    p = book(tmp_path, rows, SPANS)
    s = read(p, region="A1:B8")
    assert s.sections == "visits"
    assert read(p, region="A2:B8").sections is None
    assert read(p, region="A1:B8", header_row=3).sections is None
    mod = runtime(tmp_path, monkeypatch)
    for i, j, text in [(0, 0, "Other (kg)"), (1, 0, "1 h")]:
        copy = strata()
        copy[i][j] = text
        p = book(tmp_path, copy, SPANS)
        with pytest.raises(ValueError, match="data_header_invalid"):
            mod.read_sections_xlsx(p, "Raw", s.sections, s.section_details, s.region)
    p = book(tmp_path, strata(), ("A1:C1", *SPANS[1:]))
    assert read(p, region=s.region).sections != "visits"
    with pytest.raises(ValueError, match="data_header_invalid"):
        mod.read_sections_xlsx(p, "Raw", s.sections, s.section_details, s.region)


@pytest.mark.parametrize("times", [("1 mS", "4 mS"), ("2 S", "8 S"), ("1 H", "2 H")])
def test_conductance_and_inductance_are_not_durations(tmp_path, times):
    rows = strata()
    rows[1][:2] = times
    assert read(book(tmp_path, rows, SPANS), region="A1:B8").sections != "visits"


def test_repeated_numeric_rows_are_not_panel_headers(tmp_path):
    rows = strata()
    rows[1][:8] = [1, 2, None, 1, 2, None, 1, 2]
    assert not layout.data_blocks(book(tmp_path, rows, SPANS), "Raw")


def test_gaps_or_mixed_rows_preserve_the_usual_reading(tmp_path):
    rows = strata()
    rows[4][1] = "not measured"
    assert read(book(tmp_path, rows, SPANS), region="A1:B8").sections != "visits"
    rows = strata()
    rows[3][0:2] = [None, None]
    assert read(book(tmp_path, rows, SPANS), region="A1:B8").sections != "visits"
