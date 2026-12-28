# ruff: noqa: F811 - project 是测试夹具
"""同一量的两条测量共用部分横坐标。缺测位置不补零、不连线，两条重合的点仍要分别可见。"""

from __future__ import annotations

import ast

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

AREA = "A1:C16"
X = "Position (µm)"
Y = "Force (pN)"
COLS = [X, Y + " · left", Y + " · right"]


def scan(title="Width = 3"):
    return [
        [title],
        ["Position", "Force"],
        ["µm", "pN"],
        [None, "left", "right"],
        [0, 2, 2],
        [1, 3, "--"],
        [2, "--", 4],
        [4, 2.5, 5],
        [5, 1.5, "--"],
        [6, "--", 6],
        [8, 2, 1],
        [9, 3, 3],
        [10, 0, 4],
        [11, "--", "--"],
        ["--", "--", "--"],
        ["--"],
    ]


def test_each_measurement_has_its_own_locations_and_unit(tmp_path, monkeypatch):
    rows = scan()
    path = book(tmp_path, rows)
    s = read(path, region=AREA)
    assert s.sections == "sparse_series" and s.header_line == 2
    assert s.columns == COLS
    assert s.row_numbers == list(range(5, 15))
    assert [[float(x) if x else None for x in row] for row in s.rows] == [
        [None if v == "--" else v for v in row] for row in rows[4:14]
    ]
    again = read(path, region=AREA, header_row=2)
    assert (again.columns, again.rows) == (s.columns, s.rows)
    module = runtime(tmp_path, monkeypatch)
    assert module.read_sections_xlsx(path, "Raw", s.sections, s.section_details, AREA) == (
        s.columns,
        s.rows,
    )


def test_observations_not_a_depth_histogram_or_a_fitted_line(project):
    _m, client, figs, _s = project
    folder = figs / "data"
    folder.mkdir(exist_ok=True)
    path = book(folder, scan())
    serial = path.read_bytes()
    d = propose(
        client, table=path.name, sheet="Raw", region=AREA, understand=False, render="lazy"
    ).get_json()
    assert d["kind"] == "candidates"
    (first,) = d["items"]
    assert first["title_code"] == "scatter"
    v = first["values"]
    assert (v["x"], v["y"]) == (X, COLS[1:])
    assert v["layers"] == [dict(mark="points", summary="none", role="main")]
    assert first["unplotted"]["count"] == 1
    result = commit(client, d["session"], first["id"]).get_json()
    assert result["task"]["outcome"] == "completed" and result["data_check"] != "mismatch"
    assert path.read_bytes() == serial


def test_panel_title_axes_and_marker_legend_use_the_same_fields(tmp_path):
    rows = scan()
    other = scan("Width = 5")
    data = [a + [None] * (4 - len(a)) + b for a, b in zip(rows, other)]
    path = book(tmp_path, data)
    blocks = layout.data_blocks(path, "Raw")
    assert [(b["region"], b["title"]) for b in blocks] == [
        (AREA, "Width = 3"),
        ("E1:G16", "Width = 5"),
    ]
    out = proposal.propose(
        tmp_path,
        project="p",
        folder=None,
        table=path.name,
        sheet="Raw",
        region="E1:G16",
        render="lazy",
        understand=False,
    )
    try:
        w = out["items"][0]
        session, item = proposal.get_item("p", out["session"], w["id"])
        script = session.dir / "tavotto_figures" / (item.stem + ".py")
        source = script.read_text(encoding="utf8")
        params = {
            node.targets[0].id: ast.literal_eval(node.value)
            for node in ast.parse(source).body
            if isinstance(node, ast.Assign)
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id in ("XLABEL", "YLABEL", "YLABELS", "SERIES_MARKERS")
        }
        assert [params["XLABEL"], params["YLABEL"], params["YLABELS"]] == [X, Y, ["left", "right"]]
        assert "Width = 5" in source and "Width = 3" not in source
        (_, inner, _), (_, outer, stroke) = params["SERIES_MARKERS"]
        assert outer - stroke > inner
    finally:
        if out.get("session"):
            proposal.discard("p", out["session"])


@pytest.mark.parametrize(
    "i,j,cell",
    [
        (0, 1, "extra"),
        (1, 1, "Position"),
        (2, 0, "unknown"),
        (2, 2, "mN"),
        (3, 1, "right"),
        (3, 2, "SEM"),
        (3, 2, "95% CI"),
        (3, 2, "fit"),
        (3, 2, " "),
        (3, 2, 4),
        (6, 1, "ND"),
        (6, 1, "<0.1"),
        (6, 1, "*"),
        (6, 1, "#REF!"),
        (6, 0, 1),
        (7, 0, "--"),
        (9, 0, ""),
        (14, 2, 8),
    ],
)
def test_not_a_general_missing_value_substitution(tmp_path, i, j, cell):
    rows = scan()
    rows[i] += [None] * (3 - len(rows[i]))
    rows[i][j] = cell
    p = book(tmp_path, rows)
    try:
        s = read(p, region=AREA)
    except adf.DataSourceError:
        return
    assert s.sections != "sparse_series"


def test_selected_columns_and_header_row_still_override_inference(tmp_path):
    p = book(tmp_path, scan())
    views = _proposed_items(
        tmp_path,
        table=p.name,
        sheet="Raw",
        region=AREA,
        answers=dict(x=X, y=COLS[-1], group="none"),
    )
    assert views[0]["values"]["x"] == X and views[0]["values"]["y"] == [COLS[-1]]
    assert read(p, region=AREA, header_row=4).sections != "sparse_series"


def test_changed_series_or_missing_symbol_cannot_reuse_stored_meaning(tmp_path, monkeypatch):
    p = book(tmp_path, scan())
    s = read(p, region=AREA)
    assert s.sections == "sparse_series"
    mod = runtime(tmp_path, monkeypatch)
    for i, j, text in [
        (0, 0, "Width = 4"),
        (1, 1, "Resistance"),
        (2, 1, "nN"),
        (3, 2, "middle"),
        (5, 2, "ND"),
    ]:
        rows = scan()
        rows[i][j] = text
        path = book(tmp_path, rows)
        with pytest.raises(ValueError, match="data_header_invalid"):
            mod.read_sections_xlsx(path, "Raw", s.sections, s.section_details, AREA)
