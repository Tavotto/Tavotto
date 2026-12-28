# ruff: noqa: F811 - project 是测试夹具
"""表头和单位行属于整列。文献和地区可以换，原始测量值不能拿来充当下一段的列名。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_layout as layout, ai_data_propose as prop
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book, read

CITATIONS = (
    "West et al., 1999 (https://doi.org/10.1000/alpha)",
    "Chan et al., 2020 (https://doi.org/10.1000/bravo)",
)
LABELS = [v.split(" (")[0] for v in CITATIONS]
X = "Δ[Ca2+]"
Y = "Mg/Ca"


def measurements(first="Shelf", offset=0):
    return [
        [first],
        [],
        [CITATIONS[0]],
        ["Species", "Core", X, Y],
        [None, None, "μmol/kg", "μmol/mol"],
        ["Type A", "aa-1", 20.12345, 100.22162 + offset],
        ["Type A", "aa-1", 20.12345, 101.40 + offset],
        ["Type A", "ba-1", 41.55321, 88.2 + offset],
        [],
        ["Type B", "hi-2", 11.32562, 79.12345 + offset],
        ["Type B", "hi-2", 11.32562, 77.4 + offset],
        ["Type B", "kk-3", 47.22231, 64.3 + offset],
        [],
        [CITATIONS[1]],
        [None, "North Sea"],
        ["Type C", "hk-8", 92.51, 30.2 + offset],
        ["Type C", "hk-9", 40.2, None],
        ["Type C", "hk-10", -5.3, 17.4 + offset],
        [],
        [None, "Atlantic Ocean"],
        ["Type C", "xx-1", -0.4, 2.5 + offset],
        ["Type B", "xx-3", 7, 1.1 + offset],
        ["Type B", "xx-8", 14, 0.8 + offset],
    ]


def combined():
    return [
        (r + [None] * 5)[:5] + t
        for r, t in zip(measurements(), measurements("Offshore", 50), strict=True)
    ]


def test_suggest_a_complete_block_including_units_and_sources(tmp_path):
    p = book(tmp_path, combined())
    choices = {v["region"]: v for v in layout.data_blocks(p, "Raw")}
    assert "A1:D23" in choices and "F1:I23" in choices
    for area, title in [("A1:D23", "Shelf"), ("F1:I23", "Offshore")]:
        row = choices[area]
        assert row["rows"] == 12 and row["width"] == 6
        assert row["title"] == title
        assert row["columns"] == ["Species", "Core", X, Y, "Source", "Area"]
    assert not any("11.32562" in c for q in choices.values() for c in q["columns"])


def test_citation_resets_location_and_measurements_are_not_column_names(tmp_path, monkeypatch):
    p = book(tmp_path, combined())
    s = read(p, region="F1:I23")
    assert s.sections == "cited_pairs" and s.header_line == 4
    assert s.row_numbers == [6, 7, 8, 10, 11, 12, 16, 17, 18, 21, 22, 23]
    assert s.columns == ["Species", "Core", X, Y, "Source", "Area"]
    assert s.col_units == {X: "μmol/kg", Y: "μmol/mol"}
    assert adf.axis_label(X, s) == X + " (μmol/kg)" and adf.axis_label(Y, s) == Y + " (μmol/mol)"
    assert [row[4] for row in s.rows] == [LABELS[0]] * 6 + [LABELS[1]] * 6
    assert [row[5] for row in s.rows] == [""] * 6 + ["North Sea"] * 3 + ["Atlantic Ocean"] * 3
    assert [float(row[3]) if row[3] else None for row in s.rows] == [
        combined()[i - 1][8] for i in s.row_numbers
    ]
    assert read(p, region=s.region, header_row=4).rows == s.rows
    mod = runtime(tmp_path, monkeypatch)
    assert mod.read_sections_xlsx(p, "Raw", s.sections, s.section_details, s.region) == (
        s.columns,
        s.rows,
    )
    assert s.rows[7][3] == ""
    changed = combined()
    changed[4][8] = "mg/kg"
    book(tmp_path, changed)
    with pytest.raises(ValueError, match="data_header_invalid"):
        mod.read_sections_xlsx(p, "Raw", s.sections, s.section_details, s.region)


def test_no_species_column_and_numeric_station_identifiers(tmp_path):
    data = measurements()
    for row in data:
        if len(row) == 4:
            row.pop(0)
        elif len(row) == 2:
            row.pop(0)
    data[4][0] = "North Sea"
    data[5][0] = 42
    data[14] = []
    p = book(tmp_path, data)
    s = read(p, region="A1:C23")
    assert s.sections == "cited_pairs" and s.columns == ["Core", X, Y, "Source", "Area"]
    assert s.rows[0][0] == "42" and s.rows[0][-1] == "North Sea"
    assert s.rows[6][-1] == ""


def test_default_shows_one_point_per_valid_pair_no_cross_site_lines(project):
    _, client, figs, _s = project
    folder = figs / "data"
    folder.mkdir(exist_ok=True)
    p = book(folder, combined())
    before = p.read_bytes()
    opts = dict(table=p.name, sheet="Raw", region="A1:D23")
    out = propose(client, **opts, render="lazy", understand=False).get_json()
    item = out["items"][0]
    assert item["title_code"] == "scatter"
    v = item["values"]
    assert v["x"] == X and v["y"] == [Y] and v["group"] == "Source"
    assert v["layers"] == [{"mark": "points", "summary": "none", "role": "main"}]
    assert item["unplotted"]["count"] == 1
    result = commit(client, out["session"], item["id"]).get_json()
    assert result["task"]["outcome"] == "completed" and result["data_check"] != "mismatch"
    assert before == p.read_bytes()


def test_explicit_roles_and_missing_y_keep_original_sheet_coordinates(tmp_path):
    p = book(tmp_path, combined())
    opts = dict(table=p.name, sheet="Raw", region="F1:I23")
    d = prop.propose(tmp_path, project="p", folder=None, render="lazy", understand=False, **opts)
    try:
        item = d["items"][0]
        _, c = prop.get_item("p", d["session"], item["id"])
        skipped = prop.unplotted_rows(read(p, region=opts["region"]), c.recipe)
        assert [q["row"] for q in skipped] == [17]
    finally:
        prop.discard("p", d["session"])
    explicit = _proposed_items(tmp_path, **opts, answers={"x": Y, "y": X, "group": "Species"})
    assert explicit[0]["values"]["x"] == Y and explicit[0]["values"]["group"] == "Species"


@pytest.mark.parametrize(
    ("i", "j", "bad"),
    [
        (0, 0, 1),
        (2, 0, "10.1000/alpha"),
        (3, 1, "Time"),
        (3, 2, "SD"),
        (3, 3, "source"),
        (3, 3, "Signal (kg)"),
        (4, 2, "Time"),
        (4, 3, ""),
        (8, 0, "New table"),
        (9, 2, "#REF!"),
        (10, 3, "three"),
        (13, 0, CITATIONS[0]),
        (13, 0, "A footnote"),
        (14, 1, "Arbitrary label"),
        (19, 1, "2020"),
        (20, 1, None),
    ],
)
def test_ambiguous_layout_has_no_shared_measured_columns(i, j, bad):
    rows = measurements()
    rows[i] = rows[i] or [None]
    rows[i][j] = bad
    table = [[str(c) if c is not None else "" for c in (row + [None] * 4)[:4]] for row in rows]
    keep = [k for k, r in enumerate(table) if any(r)]
    assert not adf.cited_pairs([table[k] for k in keep], [i + 1 for i in keep])


def test_numeric_station_codes_do_not_authorize_a_missing_data_row_from_another_source(tmp_path):
    rows = measurements()
    for row in rows:
        if len(row) == 4:
            row.pop(0)
        elif len(row) == 2:
            row.pop(0)
    rows.insert(18, ["hi-8"])
    p = book(tmp_path, rows)
    # 只有上一处来源有这个站号前缀。
    assert read(p, region="A1:C24").sections != "cited_pairs"
    rows[18] = ["hk-12"]
    book(tmp_path, rows)
    s = read(p, region="A1:C24")
    assert s.sections == "cited_pairs" and 19 in s.row_numbers
    assert s.rows[s.row_numbers.index(19)][1:3] == ["", ""]


def test_caption_must_not_cover_an_unrelated_panel_in_between():
    rows = measurements()
    source = combined()
    cells = [[str(v) if v is not None else "" for v in (r + [""] * 9)[:9]] for r in source]
    for i, row in enumerate(cells):
        row[4:5] = ["", str(i), "unrelated", ""]
    blocks = [{"range": "A10:L12", "data": True}]
    layout._cited_ranges(cells, list(range(1, len(rows) + 1)), blocks)
    assert next(b for b in blocks if b["range"] == "A10:L12")["data"]
