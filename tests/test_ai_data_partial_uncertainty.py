"""多条同量曲线有逐列误差，同时报告另一个量。分开画，不让后一列吞掉全部误差。"""

from __future__ import annotations

import pytest

from tests.test_ai_data_common_misreads import YIELDS
from tests.test_ai_data_err_column import candidates, run_script
from tests.test_ai_data_first_choice import _items
from tests.test_ai_data_named_rows import _mess, _top
from tests.test_ai_data_propose import needs_worker


def readings():
    cols = [_mess(8, 300, 700), _mess(8, 9, 20, 2), _mess(8, 8, 40, 3), _mess(8, 1, 3, 4)]
    return [[100 * k, *v] for k, v in enumerate(zip(*cols, _mess(8, 90, 98, 7)))]


def test_numeric_temperature_keeps_both_errors_and_other_quantity(tmp_path):
    items = _items(tmp_path, ["Temperature", *YIELDS], readings())
    assert _top(items) == ("line_err", "Temperature", ["C2 yield", "C3 yield"])
    curves, other = items
    assert [(e["y"], e["column"], e["kind"]) for e in curves["error_columns"]] == [
        ("C2 yield", "C2-Error", "unknown"),
        ("C3 yield", "C3-Error", "unknown"),
    ]
    assert curves["quantity"] == "yield"
    assert _top([other]) == ("line_points", "Temperature", ["C2+ selectivity"])
    assert other["quantity"] == "C2+ selectivity"
    assert not ({"error", "error_column", "error_columns"} & other.keys())
    assert all(i["unplotted"]["count"] == 0 for i in items)


@needs_worker
def test_script_uses_real_x_and_both_reported_deviations(tmp_path):
    rows = [["Temperature", *YIELDS], *reversed(readings())]
    rec = candidates(tmp_path / "source", rows).items[0].recipe
    calls, pdf = run_script(tmp_path, rows, rec)
    assert pdf and len(calls) == 2
    for call, j in zip(calls, (1, 3)):
        assert call["x"] == [r[0] for r in readings()]
        assert call["y"] == [r[j] for r in readings()]
        assert call["yerr"] == [r[j + 1] for r in readings()]


def test_order_follows_measure_names_even_if_error_columns_are_reversed(tmp_path):
    header = ["time", "Current", "Red signal", "Blue signal", "Blue signal SEM", "Red signal SD"]
    rows = [[x, c, a, b, eb, ea] for x, a, ea, b, eb, c in reversed(readings())]
    result = candidates(tmp_path, [header, *rows])
    a, b = result.items
    assert a.recipe.x == b.recipe.x == "time"
    assert a.recipe.y == ("Red signal", "Blue signal")
    assert a.recipe.err == ("Red signal SD", "Blue signal SEM")
    assert a.recipe.err_kind == ("sd", "sem")
    assert b.recipe.y == ("Current",) and b.recipe.err is None
    assert result.roles["y"] == list(a.recipe.y)
    assert result.roles["x_basis"] != "picked_user"


@pytest.mark.parametrize("other", ["C4 yield", "n", "P value"])
def test_no_splitting_an_incomplete_series_or_plotting_summary_metadata(tmp_path, other):
    header = ["Temperature", *YIELDS[:-1], other]
    out = candidates(tmp_path, [header, *readings()])
    if other == "C4 yield":
        assert out.items[0].recipe.y == ("C2 yield", "C3 yield", other)
        assert all(c.recipe.err is None for c in out.items)
    else:
        assert all(other not in c.recipe.y for c in out.items)


@pytest.mark.parametrize("bad", ["negative", "missing", "duplicate_x", "mixed_units", "unassigned"])
def test_partial_error_evidence_does_not_establish_two_curves(tmp_path, bad):
    header = ["time", "Red signal", "Red signal SD", "Blue signal", "Blue signal SD", "Current"]
    rows = readings()
    if bad == "negative":
        rows[3][2] = -1
    elif bad == "missing":
        rows[3][4] = ""
    elif bad == "duplicate_x":
        rows[3][0] = rows[2][0]
    elif bad == "mixed_units":
        header[1:5] = [
            "Red signal (V)",
            "Red signal SD (V)",
            "Blue signal (mV)",
            "Blue signal SD (mV)",
        ]
    else:
        header[4] = "SD"
    result = candidates(tmp_path, [header, *rows])
    assert not any(c.quantity == "signal" for c in result.items)


@pytest.mark.parametrize(
    "last", ["C4-yield", "Batch", "run", "index", "C4 yield (%)", "Unlabelled"]
)
def test_another_number_does_not_establish_another_quantity(tmp_path, last):
    header = ["Temperature", *YIELDS[:-1], last]
    out = candidates(tmp_path, [header, *readings()])
    assert all(i.quantity != "yield" for i in out.items)


def test_explicit_selection_wins(tmp_path):
    rows = [["Temperature", *YIELDS], *readings()]
    chosen = candidates(tmp_path, rows, picks={"x": "Temperature", "y": "C2+ selectivity"})
    assert chosen.items and all(c.recipe.y == ("C2+ selectivity",) for c in chosen.items)
    chosen = candidates(tmp_path, rows, picks={"y": YIELDS[::2]})
    assert chosen.items and all(
        c.recipe.y == tuple(YIELDS[::2]) and not c.recipe.err for c in chosen.items
    )
