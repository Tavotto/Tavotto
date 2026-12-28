# ruff: noqa: F811 - project 是测试夹具
"""同量多通道的原始记录没有时间列。逐行核对合计，不编造物理时间。"""

from __future__ import annotations

import math
import random

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_layout as layout
from tests.test_ai_data_clock_series import csv
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book

EN = ["Signal on detector 1", "Signal on detector 2", "Total signal"]
ZH = ["通道1光强", "通道2光强", "总光强"]


def traces(header=EN):
    rows = [list(header)]
    for i in range(240):
        a, b = 9.0 + math.sin(i / 25), 6.5 + math.cos(i / 24)
        rows.append([a, b, a + b])
    return rows


def workbook(tmp_path, rows):
    return book(tmp_path, [[a, b, None, c] for a, b, c in rows])


@pytest.mark.parametrize("source", ["xlsx", "csv"])
def test_two_signals_and_their_reported_sum_get_the_same_index(project, source):
    _m, client, figs, _s = project
    data = figs / "data"
    data.mkdir(exist_ok=True)
    if source == "xlsx":
        header = [
            "Light intensity on WG1",
            "Light intensity on WG2",
            "Total light intensity (inset)",
        ]
        axis = "Observation index"
        p = workbook(data, traces(header))
    else:
        header, axis = ZH, "观测序号"
        p = csv(data, traces(header))
    s = adf.inspect_data_source(p, v2=True)
    assert s.columns == [axis, *header]
    assert [r[0] for r in s.rows] == [str(i) for i in range(1, 241)]
    assert s.row_numbers == list(range(2, 242))
    assert adf._sheet_letters(s) == dict(zip(header, "ABD" if source == "xlsx" else "ABC"))
    out = propose(client, table=p.name, render="lazy", understand=False).get_json()
    top = out["items"][0]
    assert top["title_code"] == "trend_facets"
    assert (top["values"]["x"], top["values"]["y"]) == (axis, header)
    assert top["values"]["panels"] == [0, 0, 1]
    assert not any("reading" in item for item in out["items"])
    assert commit(client, out["session"], top["id"]).get_json()["data_check"] == "verified"
    (script,) = (data / "tavotto_figures").glob("*_figure*.py")
    assert "tp.channel_table(" in script.read_text(encoding="utf-8")


def test_the_script_rechecks_the_reported_total(tmp_path, monkeypatch):
    data = traces()
    p = workbook(tmp_path, data)
    s = adf.inspect_data_source(p, v2=True)
    assert s.columns[1:] == EN
    assert "channel_table(" in layout._call(s, p, "tp")
    rt = runtime(tmp_path, monkeypatch)
    table = rt.read_xlsx(p, "Raw", s.header_row, False, s.header_layers)
    assert rt.channel_table(table, s.columns) == (s.columns, s.rows)
    data[60][-1] *= 0.98
    workbook(tmp_path, data)
    with pytest.raises(ValueError):
        rt.channel_table(rt.read_xlsx(p, "Raw", s.header_row, False, s.header_layers), s.columns)


def test_a_user_can_compare_the_two_channels_directly(tmp_path):
    csv(tmp_path, traces())
    requested = {"x": EN[0], "y": EN[1]}
    items = _proposed_items(tmp_path, answers=requested)
    assert (items[0]["values"]["x"], items[0]["values"]["y"]) == (EN[0], [EN[1]])


@pytest.mark.parametrize(
    "fault",
    [
        "gap",
        "sum",
        "state",
        "name",
        "label",
        "zero",
        "total",
        "few",
        "real_time",
        "shuffle",
        "precision",
    ],
)
def test_an_unrelated_table_never_acquires_an_axis(tmp_path, fault):
    data = traces()
    if fault == "gap":
        data[6][0] = ""
    elif fault == "sum":
        data[-1][2] += 1
    elif fault == "state":
        for i, row in enumerate(data[1:]):
            row[:] = [i % 2, 1 - i % 2, 1]
    elif fault == "name":
        data[0][1] = "Signal on sensor 2"
    elif fault == "label":
        data[0][0] = "Signal on detector 3"
    elif fault == "zero":
        for row in data[1:]:
            row[:] = [0, 0, 0]
    elif fault == "total":
        data[0][-1] = "Other signal"
    elif fault == "few":
        data = data[:7]
    elif fault == "real_time":
        data = [["Time (s)", *data[0]], *[[i / 2, *row] for i, row in enumerate(data[1:])]]
    elif fault == "shuffle":
        data[1:] = random.Random(4).sample(data[1:], len(data) - 1)
    elif fault == "precision":
        data[1][:] = [1e308, 1e308, 1e308]
    s = adf.inspect_data_source(csv(tmp_path, data), v2=True)
    assert s.columns == data[0]


def test_the_reported_value_survives_roundoff(tmp_path):
    data = traces()
    data[100][-1] += 1e-12
    p = csv(tmp_path, data)
    s = adf.inspect_data_source(p, v2=True)
    assert s.columns[0] == "Observation index"
    assert float(s.rows[99][-1]) == data[100][-1]
    assert adf.inspect_data_source(p).columns == EN
