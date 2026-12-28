# ruff: noqa: F811 - project 是测试夹具
"""并排的观测与拟合：不跨横轴拼 y，不拿自变量当测量，原误差逐列对齐。"""

from __future__ import annotations

import pytest

from tavotto.engine import (
    ai_data_conventions as conventions,
    ai_data_figure as adf,
    ai_data_recipe as r,
)
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_xlsx_layers import book, read


def _top(tmp_path, **answers):
    return _proposed_items(tmp_path, answers=answers)[0]


def _phases(tmp_path, error="signal_error"):
    return book(
        tmp_path,
        [
            ["variable", "X1", "Y1", "Y1_error", "X2", "Y2"],
            ["name", "Angle", "signal", error, "Angle", "reference"],
            ["unit", "rad", None, None, "rad", None],
            *[[None, i, i * i, 0.2, i / 2, i + 2] for i in range(5)],
            [None, None, None, None, 2.5, 4],
        ],
    )


def test_same_axis_name_different_grids(tmp_path):
    _phases(tmp_path)
    top = _top(tmp_path)
    assert top["title_code"] == "line_err"
    assert top["values"]["x"] == "Angle (B)"
    assert top["values"]["y"] == ["signal"]
    assert top["error_column"] == "signal_error" and top["error"] == "unknown"
    other = _top(tmp_path, x="Angle (E)", y="reference")
    assert other["values"]["x"] == "Angle (E)" and other["values"]["y"] == ["reference"]


def _binned(tmp_path, shift=0, sd=0.1, second="frequency", count=5):
    rows = [
        [
            "Left · Bin Center",
            "Left · frequency",
            "Left · SD",
            "Left · fit · Independent Variable",
            "Left · fit · model",
            "Right · Bin Center",
            "Right · " + second,
            "Right · SD",
        ]
    ]
    rows.extend(
        [
            [i, 0.1 * i, sd, i / 2, 2 * i, i + shift if i < count else None, i / 4, 0.2]
            for i in range(5)
        ]
    )
    rows.append([None, None, None, 2.5, 11, None, None, None])
    p = tmp_path / "measurements.csv"
    p.write_text(
        "\n".join(",".join("" if v is None else str(v) for v in row) for row in rows),
        encoding="utf-8",
    )
    return adf.inspect_data_source(p, v2=True)


def test_bin_centers_keep_own_errors_and_ignore_independent_fit_axes(tmp_path):
    s = _binned(tmp_path)
    top = _top(tmp_path)
    assert top["title_code"] == "line_err"
    v = top["values"]
    assert v["x"] == s.columns[0] and v["y"] == [s.columns[1], s.columns[6]]
    assert [err["column"] for err in top["error_columns"]] == [s.columns[2], s.columns[7]]


@pytest.mark.parametrize("kwargs", [{"shift": 0.01}, {"sd": -1}, {"second": "other"}, {"count": 4}])
def test_never_share_axes_if_values_estimates_or_coverage_differ(tmp_path, kwargs):
    s = _binned(tmp_path, **kwargs)
    assert r._observed_curves(s) is None


def test_a_reading_beside_another_axis_does_not_automatically_become_error(tmp_path):
    assert r._observed_curves(read(_phases(tmp_path, error="offset"))) is None


@pytest.mark.parametrize("binned", [False, True])
def test_shared_axis_labels_preserve_units_and_column_bindings(project, binned):
    _m, client, figs, _s = project
    data = figs / "data"
    data.mkdir(exist_ok=True)
    if binned:
        _binned(data, second="frequency")
        name = "measurements.csv"
    else:
        _phases(data)
        name = "t.xlsx"
    out = propose(client, table=name, render="lazy", understand=False).get_json()
    item = out["items"][0]
    assert item["title_code"] == "line_err"
    assert commit(client, out["session"], item["id"]).get_json()["data_check"] == "verified"
    (script,) = (data / "tavotto_figures").glob("*_figure*.py")
    text = script.read_text("utf-8")
    if binned:
        assert "X = 'Left · Bin Center'" in text and "XLABEL = 'Bin Center'" in text
    else:
        assert "X = 'Angle (B)'" in text and "XLABEL = 'Angle (rad)'" in text


def test_layer_separator_is_not_part_of_y_title():
    assert conventions.shared_quantity(["A · Probability (%)", "B · Probability (%)"]) == (
        "Probability (%)",
        ["A", "B"],
    )


def _flat_bins():
    return [
        ["Bin Center", "Density", "SD", "Independent Variable", "Fitted curve"],
        [1, 0.1, 0.01, 1, 0.11],
        [2, 0.5, 0.02, 1.5, 0.32],
        [3, 0.3, 0.01, 2, 0.54],
        [4, 0.1, 0.03, 2.5, 0.37],
        [None, None, None, 3, 0.29],
        [None, None, None, 3.5, 0.18],
        [None, None, None, 4, 0.10],
    ]


def test_selected_histogram_does_not_add_a_longer_fitted_grid(project):
    _m, client, figs, _s = project
    data = figs / "data"
    data.mkdir(exist_ok=True)
    path = book(data, _flat_bins())
    with adf.xlsxread.XlsxBook(path, max_columns=64) as workbook:
        lean = adf._summarize_book(
            workbook, "Raw", region="A1:E8", keep_rows=False, parse=adf.parse_cell
        )
    assert not lean.rows and lean.stated_errors == (("SD", "Density"),)
    options = dict(table=path.name, sheet="Raw", region="A1:E8", render="lazy", understand=False)
    out = propose(client, **options).get_json()
    item = out["items"][0]
    assert item["title_code"] == "line_err"
    assert item["values"]["x"] == "Bin Center" and item["values"]["y"] == ["Density"]
    assert item["error_column"] == "SD" and item["error"] == "sd"
    assert item["facts"]["drawn"] == 4
    assert commit(client, out["session"], item["id"]).get_json()["data_check"] == "verified"
    picked = propose(
        client, **options, answers={"x": "Independent Variable", "y": "Fitted curve"}
    ).get_json()
    manual = picked["items"][0]
    assert manual["values"]["y"] == ["Fitted curve"] and not manual.get("error_column")


@pytest.mark.parametrize(
    "row,col,change",
    [
        (0, 0, "Weight"),
        (0, 3, "Response"),
        (0, 4, "Detector"),
        (0, 2, "Offset"),
        (1, 2, -1),
        (2, 0, 1),
        (5, 4, None),
        (5, 3, 2.5),
    ],
)
def test_a_column_after_the_bins_alone_cannot_resolve_an_error(tmp_path, row, col, change):
    raw = _flat_bins()
    raw[row][col] = change
    s = read(book(tmp_path, raw), region="A1:E8")
    assert r._observed_curves(s) is None


def test_equal_sample_counts_with_misaligned_errors_are_not_enough(tmp_path):
    rows = _flat_bins()
    rows[5][2], rows[2][2] = rows[2][2], None
    s = read(book(tmp_path, rows), region="A1:E8")
    assert r.error_owners(s) == {"SD": None}
