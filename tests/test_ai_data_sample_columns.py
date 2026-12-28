# ruff: noqa: F811 - project 是测试夹具
"""一项测量、各组并列。对照与处理的值不能按行相连，报告的三行统计量没有自己的列名。"""

from __future__ import annotations

import ast
import statistics

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_layout as layout,
    ai_data_propose as proposal,
)
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book, read


def panel(group="Center", labels=("Control/A", "Treated/A"), offset=0):
    x = [10 + offset, 11 + offset, 7 + offset, 13 + offset, 9 + offset]
    y = [0.0, 0.4, 0.22, 0.28]
    return [
        [f"Average number of particles per unit area at {group} (1/mm²)"],
        [None, None, *labels],
        *[[None, None, v, y[i] if i < len(y) else None] for i, v in enumerate(x)],
        [],
        [None, "Mean", *(statistics.mean(q) for q in (x, y))],
        [None, "Std. Deviation", *(statistics.stdev(q) for q in (x, y))],
        [None, "Std. Error of Mean", *(statistics.stdev(q) / len(q) ** 0.5 for q in (x, y))],
    ]


def sheet(tmp_path):
    return book(tmp_path, [*panel(), [], [], *panel("Edge", offset=8)], ["A1:G1", "A14:G14"])


def test_only_the_raw_observations_are_selectable_and_the_two_captions_differ(tmp_path):
    p = sheet(tmp_path)
    choices = layout.data_blocks(p, "Raw")
    assert [q["region"] for q in choices] == ["A1:D7", "A14:D20"]
    assert all(q["rows"] == 5 and q["width"] == 2 for q in choices)
    for item, label in zip(choices, ("Center", "Edge"), strict=True):
        assert label in item["title"] and len(item["title"]) <= layout.LAYOUT_CELL_CHARS
    view = layout.table_layout(p, "Raw")
    assert {b["range"] for b in view["blocks"] if b["data"]} == {"A1:D7", "A14:D20"}
    assert view["cells"]["B9"] == "Mean"


@pytest.mark.parametrize("area", ["A1:D7", "A1:D11"])
def test_preserve_title_units_group_sizes_and_observations(tmp_path, monkeypatch, area):
    p = sheet(tmp_path)
    s = read(p, region=area)
    assert s.sections == "sample_columns" and s.section_details == (
        panel()[0][0],
        "summary" if area.endswith("11") else "raw",
        "Control/A",
        "Treated/A",
    )
    assert s.columns == ["Control/A", "Treated/A"] and s.header_line == 2
    assert s.row_numbers == [3, 4, 5, 6, 7]
    assert [float(row[0]) for row in s.rows] == [10, 11, 7, 13, 9]
    assert [float(row[1]) for row in s.rows if row[1]] == [0, 0.4, 0.22, 0.28]
    assert read(p, region=area, header_row=2).rows == s.rows
    mod = runtime(tmp_path, monkeypatch)
    assert mod.read_sections_xlsx(p, "Raw", s.sections, s.section_details, s.region) == (
        s.columns,
        s.rows,
    )
    opts = dict(
        project="x",
        folder=None,
        table=p.name,
        sheet="Raw",
        region=area,
        render="lazy",
        understand=False,
    )
    out = proposal.propose(tmp_path, **opts)
    try:
        item = out["items"][0]
        assert item["title_code"] == "points_mean"
        assert item["values"]["layers"][-1]["summary"] == "mean_sd"
        assert item["values"]["stack"] == s.columns and item["values"]["x"] is None
        assert all(q["values"]["x"] is None for q in out["items"])
        session, view = proposal.get_item("x", out["session"], item["id"])
        assert not view.recipe.paired
        script = session.dir / "tavotto_figures" / (view.stem + ".py")
        titles = [
            ast.literal_eval(q.value)
            for q in ast.parse(script.read_text(encoding="utf8")).body
            if isinstance(q, ast.Assign)
            and isinstance(q.targets[0], ast.Name)
            and q.targets[0].id == "YLABEL"
        ]
        assert titles == [panel()[0][0]]
    finally:
        proposal.discard("x", out["session"])


def test_commit_and_an_explicit_axis_are_still_available(project):
    _, client, figs, _s = project
    folder = figs / "data"
    folder.mkdir(exist_ok=True)
    p = sheet(folder)
    old = p.read_bytes()
    opts = dict(table=p.name, sheet="Raw", region="A14:D20")
    explicit = _proposed_items(
        folder, **opts, answers={"x": "Control/A", "y": "Treated/A", "group": "none"}
    )
    assert explicit[0]["values"]["x"] == "Control/A"
    res = propose(client, **opts, render="lazy", understand=False).get_json()
    first = res["items"][0]
    assert first["title_code"] == "points_mean"
    result = commit(client, res["session"], first["id"]).get_json()
    assert result["task"]["outcome"] == "completed" and result["data_check"] != "mismatch"
    assert p.read_bytes() == old


@pytest.mark.parametrize(
    ("row", "col", "bad"),
    [
        (0, 0, "Different title (1/cm²)"),
        (1, 2, "Other/A"),
        (2, 2, 100),
        (6, 3, 0),
        (8, 3, 7),
        (9, 2, -3),
        (10, 2, 2),
    ],
)
def test_changed_evidence_fails_on_export_and_a_neighbour_is_not_part_of_the_selection(
    tmp_path, monkeypatch, row, col, bad
):
    rows = panel()
    p = book(tmp_path, rows, ["A1:D1"])
    raw, full = (read(p, region=area) for area in ("A1:D7", "A1:D11"))
    assert full.sections == raw.sections == "sample_columns"
    mod = runtime(tmp_path, monkeypatch)
    rows[row][col] = bad
    book(tmp_path, rows, ["A1:D1"])
    with pytest.raises(ValueError, match="data_header_invalid"):
        mod.read_sections_xlsx(p, "Raw", full.sections, full.section_details, full.region)
    if row >= 8:
        assert mod.read_sections_xlsx(p, "Raw", raw.sections, raw.section_details, raw.region) == (
            raw.columns,
            raw.rows,
        )


@pytest.mark.parametrize(
    "labels",
    [
        ("Time", "Readout"),
        ("Field (V)", "Sample"),
        ("Control/A", "SD"),
        ("WT/B", "WT/B"),
        ("Pre", "Post"),
    ],
)
def test_a_title_alone_cannot_turn_two_columns_into_treatments(tmp_path, labels):
    p = book(tmp_path, panel(labels=labels), ["A1:D1"])
    for area in ("A1:D7", "A1:D11"):
        try:
            s = read(p, region=area)
        except adf.DataSourceError:
            continue
        assert s.sections != "sample_columns"


def test_losing_an_entire_footer_invalidates_the_saved_check(tmp_path, monkeypatch):
    p = book(tmp_path, panel(), ["A1:D1"])
    s = read(p, region="A1:D11")
    assert s.sections == "sample_columns"
    book(tmp_path, panel()[:7], ["A1:D1"])
    with pytest.raises(ValueError, match="data_header_invalid"):
        runtime(tmp_path, monkeypatch).read_sections_xlsx(
            p, "Raw", s.sections, s.section_details, s.region
        )


@pytest.mark.parametrize("bad", ["Mean", "median", "mean value"])
def test_actual_stats_tables_with_headers_are_left_available(tmp_path, bad):
    rows = panel()[:7] + [
        [],
        ["Group", bad, "SD"],
        ["A", 3, 2],
        ["B", 4, 1],
        ["C", 5, 0.5],
        ["D", 6, 0.4],
    ]
    p = book(tmp_path, rows, ["A1:D1"])
    assert "A9:C13" in [d["region"] for d in layout.data_blocks(p, "Raw")]
