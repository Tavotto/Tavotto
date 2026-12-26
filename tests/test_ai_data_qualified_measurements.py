# ruff: noqa: F811 - project 是测试夹具
"""同一个条件下的独立测量，各行以表头之前的限定项区分。"""

from __future__ import annotations

import subprocess

import pytest

from tavotto.engine import ai_data_figure as A, ai_data_recipe as R, ai_data_template as T
from tests.test_ai_data_propose import commit, project, propose, put  # noqa: F401
from tests.test_ai_data_template import needs_worker, probe

HEADER = ["Energy [eV]", "Rate [Hz]", "stat +", "stat -", "sys,noise +", "sys,noise -"]
ENTRIES = [
    ["first channel, reference", 40, 4, -2, 2, -3],
    ["second channel", 20, 3, -5, 4, -6],
    ["third channel", 10, 4, -3, 2, -1],
]


def records(entries=ENTRIES):
    rows = [["#: description: common setting"]]
    for channel, *values in entries:
        rows.extend([["#: channel", channel], HEADER.copy(), [35, *values], []])
    return rows


def infer(folder, rows, **kw):
    path = put(folder, "data.csv", rows)
    s = A.inspect_data_source(path, None, v2=True)
    profile = A.profile_folder(folder)
    out = R.default_candidates(profile, confirmed=R.Confirmed(), values=s, **kw)
    return s, out, profile


def test_separate_each_error_source_and_preserve_fixed_coordinate_and_row_numbers(tmp_path):
    s, out, profile = infer(tmp_path, records())
    assert s.columns[1:] == HEADER
    assert s.row_numbers == [4, 8, 12]
    assert [r[0] for r in s.rows] == [v[0] for v in ENTRIES]
    assert [r[1] for r in s.rows] == ["35"] * 3
    assert "channel" in s.columns[0] and "Energy [eV]" in s.columns[0] and "35" in s.columns[0]
    assert [i.quantity for i in out.items] == ["stat", "sys,noise"]
    for i in out.items:
        r = i.recipe
        assert r.x == s.columns[0] and r.y == ("Rate [Hz]",)
        assert i.code == "points_err" and r.err == i.quantity + " +"
        assert r.family == "comparison" and r.orient == "h"
        assert not R.validate_recipe(profile, r, confirmed=R.Confirmed(), values=s)
    chosen = A.inspect_data_source(tmp_path / "data.csv", None, header_row=7, v2=True)
    assert chosen.row_numbers == [8, 12]


@pytest.mark.parametrize(
    "row,column,replacement",
    [
        (5, 1, ENTRIES[0][0]),
        (5, 0, "#: material"),
        (5, 0, "#: publisher"),
        (5, 1, ""),
        (6, 1, "Other rate [Hz]"),
        (7, 0, 50),
        (7, 1, "NaN"),
        (7, 3, 5),
        (7, 2, -3),
    ],
)
def test_one_failure_denies_the_interpretation_of_repeated_blocks(
    tmp_path, row, column, replacement
):
    rows = records()
    rows[row][column] = replacement
    s = A.inspect_data_source(put(tmp_path, "test.csv", rows), None, v2=True)
    assert s.columns == HEADER and "35" not in s.columns[0]


def test_an_unrelated_comment_can_never_become_a_category(tmp_path):
    rows = records()
    for row in rows:
        if len(row) == 2:
            row[0] = "#: author"
    s = A.inspect_data_source(put(tmp_path, "test.csv", rows), None, v2=True)
    assert s.columns == HEADER
    assert s.row_numbers == [4, 7, 8, 11, 12]


def test_only_one_measurement_keeps_the_confirmation_before_drawing(tmp_path):
    s, out, _ = infer(tmp_path, records(ENTRIES[:1]))
    assert not out.items and out.reasons == ("too_few_points",)
    _, chosen, _ = infer(tmp_path, records(ENTRIES[:1]), picks={"few_points": "draw"})
    assert [i.recipe.y for i in chosen.items] == [("Rate [Hz]",)] * 2
    assert all(i.recipe.x == s.columns[0] for i in chosen.items)


@needs_worker
def test_signed_errors_end_at_the_source_limits_and_are_rechecked_when_reloaded(tmp_path):
    s, out, profile = infer(tmp_path, records())
    r = out.items[0].recipe
    rendered = T.render_recipe_script(profile.tables[0], r, data_rel="data.csv", stem="fig")
    result = probe(
        tmp_path,
        rendered,
        """
from matplotlib.container import ErrorbarContainer
ax,=fig.axes
err,=[e for e in ax.containers if isinstance(e,ErrorbarContainer)]
result=[[t.get_text() for t in ax.get_yticklabels()],ax.collections[0].get_offsets().tolist(),
        [s.tolist() for s in err.lines[2][0].get_segments()], ax.get_title()]
""",
    )
    assert result[0] == [v[0] for v in ENTRIES]
    assert result[1] == [[40, 0], [20, 1], [10, 2]]
    assert result[2] == [[[38, 0], [44, 0]], [[15, 1], [23, 1]], [[7, 2], [14, 2]]]
    assert result[3] == "stat"
    broken = records()
    broken[7][3] = 5
    put(tmp_path, "data.csv", broken)
    with pytest.raises(subprocess.CalledProcessError):
        probe(tmp_path, rendered, "result = None")


def test_commit_reports_both_columns_for_the_selected_uncertainty(project):
    _, client, figs, _ = project
    put(figs, "data/table.csv", records())
    response = propose(client, table="table.csv", render="lazy", understand=False).get_json()
    a, b = response["items"]
    assert a["error_column"] == "stat +" and a["error_lower_column"] == "stat -"
    assert b["error_column"] == "sys,noise +" and b["error_lower_column"] == "sys,noise -"
    assert "bin_bounds" not in b["values"] and b["facts"]["drawn"] == 3
    assert commit(client, response["session"], b["id"]).get_json()["data_check"] == "verified"


def test_singleton_requires_explicit_api_confirmation_and_keeps_the_qualifier(project):
    _, client, figs, _ = project
    put(figs, "data/one.csv", records(ENTRIES[:1]))
    options = dict(table="one.csv", render="lazy", understand=False)
    initial = propose(client, **options).get_json()
    assert initial["kind"] == "nothing" and initial["reasons"] == ["too_few_points"]
    assert initial["params"] == {"n": 1}
    confirmed = propose(client, answers={"few_points": "draw"}, **options).get_json()
    assert [c["error_column"] for c in confirmed["items"]] == ["stat +", "sys,noise +"]
    assert all(i["facts"]["drawn"] == 1 for i in confirmed["items"])
    assert "Energy [eV] = 35" in confirmed["items"][0]["values"]["x"]


def test_extra_qualifier_and_mixed_conditions_are_not_pooled_in_one_series(tmp_path):
    rows = records()
    rows.insert(5, ["#: solvent", "another material"])
    s = A.inspect_data_source(put(tmp_path, "other.csv", rows), None, v2=True)
    assert s.columns == HEADER
    rows = records()
    rows[5][0] = "#: reaction"
    s = A.inspect_data_source(put(tmp_path, "other.csv", rows), None, v2=True)
    assert s.columns == HEADER


def test_record_numbers_are_physical_lines_and_synthetic_field_must_fit():
    text = "#: note: a\u2028b\r\n#: channel,Blue\r\nEnergy,Rate,sys +,sys -\r\n3,8,2,-1\r\n"
    header, body, rows = A.table_from_text(text, ",", 3)
    assert rows == [4] and body[0][0] == "Blue"
    with pytest.raises(ValueError):
        A.qualified_error_geometry(header, [[]], header[0], header[2], "sys +")
    wide = ["Energy", "Rate"] + [
        f"sys,s{i} {sign}" for i in range((A.MAX_COLUMNS - 2) // 2) for sign in "+-"
    ]
    assert A.qualified_records(text, 3, wide, [(4, ["0"] * len(wide))]) is None
