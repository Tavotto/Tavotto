# ruff: noqa: F811 - project 是测试夹具
"""两项测量共享时间列，各自在一组独有的时刻写满两三列。只展示确有来源的原值与列号。"""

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

AREA = "F4:K19"
TIME = "Time (s)"
FIRST, SECOND = "Microscope A", "Sensor B"
GROUPS = [[FIRST + " · " + k for k in "GH"], [SECOND + " · " + k for k in "IJK"]]
MERGES = ("A2:C2", "F2:K2")


def signals():
    head = [TIME, FIRST, None, SECOND, None, None]
    data = [head]
    for t in range(15):
        if t in (0, 3, 6, 9, 12):
            data.append([t, None, None, t, t / 2, t / 3])
        else:
            data.append([t, t + 1, t / 2, None, None, None])
    return data


def blocks():
    left = [["a", "b", "c"], [1, 2, 3], [2, 4, 6], [3, 1, 4], [1, 6, 8], [7, 9, 3], [5, 4, 8]]
    top = [
        [],
        [
            "Source data of Figure 2c. Summary",
            None,
            None,
            None,
            None,
            "Source data of Figure 2g. Readings",
        ],
        [],
    ]
    return top + [
        (left[i] if i < len(left) else [None] * 3) + [None, None] + row
        for i, row in enumerate(signals())
    ]


def test_interleaved_clocks_do_not_turn_missing_labels_into_error_bounds(tmp_path, monkeypatch):
    path = book(tmp_path, blocks(), MERGES)
    s = read(path, region=AREA)
    assert (
        s.sections == "interleaved"
        and s.columns == [TIME, *GROUPS[0], *GROUPS[1]]
        and s.header_line == 4
    )
    assert s.row_numbers == list(range(5, 20)) and not s.stated_errors
    assert [[float(v) if v else None for v in row] for row in s.rows] == signals()[1:]
    assert read(path, header_row=4, region=AREA).rows == s.rows
    mod = runtime(tmp_path, monkeypatch)
    assert mod.read_sections_xlsx(path, "Raw", s.sections, s.section_details, AREA) == (
        s.columns,
        s.rows,
    )
    for i, j, new in [(3, 8, "Changed"), (5, 5, 0), (5, 7, None), (8, 10, 3)]:
        rows = blocks()
        rows[i][j] = new
        book(tmp_path, rows, MERGES)
        with pytest.raises(ValueError, match="data_header_invalid"):
            mod.read_sections_xlsx(path, "Raw", s.sections, s.section_details, AREA)


def test_same_columns_are_named_by_the_actual_xlsx_address(tmp_path):
    p = book(tmp_path, [[None] * 24 + row for row in signals()])
    s = read(p, region="Y1:AD16")
    assert s.sections == "interleaved"
    assert s.columns == [
        TIME,
        *[f"{FIRST} · {c}" for c in ("Z", "AA")],
        *[f"{SECOND} · {c}" for c in ("AB", "AC", "AD")],
    ]
    assert s.rows[0][1:] == ["", "", "0", "0.0", "0.0"]


def test_an_exact_caption_may_name_the_choice_but_does_not_become_an_observation(tmp_path):
    path = book(tmp_path, blocks(), MERGES)
    a = {b["region"]: b for b in layout.data_blocks(path, "Raw")}
    assert AREA in a and "A4:C10" in a
    assert a[AREA]["title"] == "Figure 2g" and a["A4:C10"]["title"] == "Figure 2c"
    assert a[AREA]["rows"] == 15 and a[AREA]["width"] == 6
    assert a[AREA]["columns"] == [TIME, *GROUPS[0], *GROUPS[1]]
    for merged in ((), ("F2:J2",), ("F2:L2",), ("F2:K2", "G4:H4")):
        path = book(tmp_path, blocks(), merged)
        assert AREA not in {b["region"] for b in layout.data_blocks(path, "Raw")}
    data = blocks()
    data[2] = [None] * 5 + ["Unknown condition"]
    assert AREA not in {
        b["region"] for b in layout.data_blocks(book(tmp_path, data, MERGES), "Raw")
    }


def test_each_measurement_has_its_own_time_points_and_source_labels(tmp_path):
    p = book(tmp_path, blocks(), MERGES)
    opts = dict(table=p.name, sheet="Raw", region=AREA)
    out = proposal.propose(
        tmp_path, project="p", folder=None, render="lazy", understand=False, **opts
    )
    try:
        assert len(out["items"]) == 2
        for i, item in enumerate(out["items"]):
            label = (FIRST, SECOND)[i]
            assert item["title_code"] == "scatter" and item["quantity"] == label
            v = item["values"]
            assert v["layers"] == [dict(mark="points", summary="none", role="main")]
            assert v["x"] == TIME and v["y"] == GROUPS[i]
            assert not v.get("err") and not v.get("stack") and not v.get("paired")
            assert not item["unplotted"]["count"]
            session, saved = proposal.get_item("p", out["session"], item["id"])
            source = (session.dir / "tavotto_figures" / (saved.stem + ".py")).read_text(
                encoding="utf8"
            )
            params = {
                node.targets[0].id: ast.literal_eval(node.value)
                for node in ast.parse(source).body
                if isinstance(node, ast.Assign)
                and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id in ("XLABEL", "YLABEL", "YLABELS", "SERIES_MARKERS")
            }
            labels = list(("GH", "IJK")[i])
            assert [params["XLABEL"], params["YLABEL"], params["YLABELS"]] == [TIME, label, labels]
            markers = params["SERIES_MARKERS"]
            assert len(markers) == len(labels)
            for (_, small, inner), (_, large, stroke) in zip(markers, markers[1:]):
                assert large - stroke > small + inner
    finally:
        if out.get("session"):
            proposal.discard("p", out["session"])
    picked = _proposed_items(tmp_path, **opts, answers=dict(x=TIME, y=GROUPS[1][-1], group="none"))
    assert picked[0]["values"]["y"] == [GROUPS[1][-1]]


@pytest.mark.parametrize("i", [0, 1])
def test_saved_figures_match_points_on_their_own_clock(project, i):
    _, client, figs, _ = project
    folder = figs / "data"
    folder.mkdir(exist_ok=True)
    p = book(folder, blocks(), MERGES)
    original = p.read_bytes()
    d = propose(
        client, table=p.name, sheet="Raw", region=AREA, render="lazy", understand=False
    ).get_json()
    item = d["items"][i]
    result = commit(client, d["session"], item["id"]).get_json()
    assert result["task"]["outcome"] == "completed" and result["data_check"] == "verified"
    assert p.read_bytes() == original


@pytest.mark.parametrize(
    ("i", "j", "bad"),
    [
        (0, 0, "station"),
        (0, 0, "time"),
        (0, 1, "mean"),
        (0, 3, "95% CI"),
        (0, 3, "lower limit"),
        (0, 3, FIRST),
        (0, 4, "Sample"),
        (0, 5, "SD"),
        (2, 0, 0),
        (2, 0, "bad"),
        (2, 1, None),
        (2, 2, "#REF!"),
        (2, 1, "--"),
        (2, 4, 0),
        (2, 2, "12%"),
        (1, 5, None),
    ],
)
def test_incomplete_or_ambiguous_clocks_are_not_independent_series(i, j, bad):
    rows = signals()
    rows[i][j] = bad
    assert not parse(rows)


def parse(rows):
    grid = [[str(c) if c is not None else "" for c in r] for r in rows]
    return adf.interleaved_series(grid, list(range(1, len(rows) + 1)), 5)


def test_independent_clocks_need_more_than_contiguous_blocks_or_padding():
    rows = signals()
    for i in range(1, 16):
        rows[i] = [i, None, None, i, 1, i / 2] if i <= 5 else [i, i, 0, None, None, None]
    assert not parse(rows)
    rows = signals()
    rows[4] = [3, None, None, None, None, None]
    assert not parse(rows)
    rows = signals()
    rows[4] = [3, 1, 1, 1, 0, 0]
    assert not parse(rows)
    rows = signals()
    for row in rows[1:]:
        if row[1] is not None:
            row[2] = 0
    assert not parse(rows)
    assert parse(signals())


def test_explicit_clock_unit_is_used_for_display_only(tmp_path):
    from types import SimpleNamespace

    from tavotto.engine import ai_data_template as tpl

    data = blocks()
    data[3][5] = "time h"
    path = book(tmp_path, data, MERGES)
    table = read(path, region=AREA)
    assert table.columns[0] == "time h"
    assert tpl._trend_xlabel(SimpleNamespace(x=table.columns[0]), table) == "time (h)"
    data[4][4] = 99
    path = book(tmp_path, data, MERGES)
    assert AREA not in {v["region"] for v in layout.data_blocks(path, "Raw")}


def test_repeated_merged_heading_never_creates_two_choices(tmp_path):
    p = book(tmp_path, blocks(), (*MERGES, MERGES[1]))
    assert AREA not in {v["region"] for v in layout.data_blocks(p, "Raw")}
