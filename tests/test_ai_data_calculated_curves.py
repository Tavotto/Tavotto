"""同一信号的三种表达，以及只在首条曲线写量名的参数扫描。"""

from __future__ import annotations

import math

import pytest

from tavotto.engine import (
    ai_data_conventions as conventions,
    ai_data_figure as adf,
    ai_data_propose as P,
    ai_data_recipe as r,
)


def _save(tmp_path, header, rows):
    f = tmp_path / "series.csv"
    f.write_text("\n".join(",".join(map(str, row)) for row in [header, *rows]), encoding="utf-8")
    return adf.inspect_data_source(f, v2=True)


def _first(tmp_path, **answers):
    top = P.propose(
        tmp_path,
        project=str(tmp_path),
        folder=None,
        understand=False,
        render="lazy",
        answers=answers,
    )["items"][0]
    return top["title_code"], top["values"]["y"]


_RAW = ["Time (s)", "instrument response", "A_t/A_0", "ln(A_t/A_0)"]


def _normalized():
    return [[i, 20 - i, (20 - i) / 20, math.log((20 - i) / 20)] for i in range(6)]


def test_equal_reexpressions_are_one_curve_by_default(tmp_path):
    _save(tmp_path, _RAW, _normalized())
    assert _first(tmp_path) == ("line_points", [_RAW[2]])
    assert _first(tmp_path, y=_RAW[1])[1] == [_RAW[1]]


@pytest.mark.parametrize("col,value", [(0, 1), (1, 16.5), (2, 0), (2, ""), (3, 0.4)])
def test_all_rows_must_agree_and_be_complete(tmp_path, col, value):
    rows = _normalized()
    rows[3][col] = value
    s = _save(tmp_path, _RAW, rows)
    assert r._curves_only(s, None, {}) == {}


def test_do_not_replace_a_named_column(tmp_path):
    s = _save(tmp_path, _RAW, _normalized())
    assert r._curves_only(s, "instrument response", {}) == {}
    assert r._curves_only(s, None, {"y": _RAW[3]}) == {"y": _RAW[3]}


def test_parameter_levels_are_a_single_quantity_not_just_the_first_three(tmp_path):
    labels = ["Power (mW) [d=0.1]", "[d=0.25]", "[d=0.5]", "[d=1]", "[d=3]"]
    _save(
        tmp_path,
        ["Wavelength (nm)", *labels],
        [[400 + i, 1.0, i, 2 * i, i + i % 2, 5 - i] for i in range(6)],
    )
    assert _first(tmp_path)[1] == labels
    assert conventions.shared_quantity(labels) == ("Power (mW)", ["[d=0.1]", *labels[1:]])


@pytest.mark.parametrize("last", ["[L=2]", "[d=1.0]", "temperature [d=2]", "[d=2 ms]", "error"])
def test_unrelated_columns_are_not_combined_as_parameter_levels(last):
    assert conventions.shared_quantity(["Power (mW) [d=0]", "[d=1]", last]) is None
