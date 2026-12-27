"""不同样地按样本号登记的观测记录，不按乱序日期取均值。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as r
from tests.test_ai_data_first_choice import _proposed_items

_ORDER = [4, 9, 1, 8, 6, 7, 5, 3, 10, 2, 1, 9, 2, 8, 9, 3, 7]


def _log(tmp_path, *, order=_ORDER, tail="drain mm", extra="temp (K)", code="ID"):
    path = tmp_path / "log.csv"
    lines = [f"{code},station,Date,input (mm),{tail},{extra}"]
    for i, d in enumerate(order):
        lines.append(
            f"{i + 1},{1 + i // 6},2026-02-{d:02},{d * d / 3},{d / (i + 1) + i / 7},{280 + d / 3 + i / 10}"
        )
    path.write_text("\n".join(lines), encoding="utf-8")
    return adf.inspect_data_source(path, v2=True)


def _top(tmp_path, **answers):
    return _proposed_items(tmp_path, answers=answers)[0]


def test_paired_physical_readings_are_scattered_even_with_a_log_date(tmp_path):
    _log(tmp_path)
    item = _top(tmp_path)
    assert item["title_code"] == "scatter"
    assert item["values"]["x"] == "input (mm)"
    assert item["values"]["y"] == ["drain mm"]
    assert _top(tmp_path, x="Date", y="temp (K)")["values"]["x"] == "Date"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"order": sorted(_ORDER)},
        {"order": sorted(_ORDER, reverse=True)},
        {"tail": "drain cm"},
        {"tail": "drain mol mm"},
        {"tail": "drain"},
        {"extra": "surface_mm"},
        {"order": _ORDER[:8]},
    ],
)
def test_chronological_records_or_unmatched_readings_have_no_override(tmp_path, kwargs):
    assert r._logged_measurements(_log(tmp_path, **kwargs)) is None


def _followup(tmp_path, head, ids, order=(0, 1, 2, 3), lead=False):
    rows = [
        [s, f"2026-03-{d:02}", 18 + d * 0.4 + (i * 7 + d) % 5 / 3, 1 + d * 0.03 + (i + d) % 4 / 9]
        for i, s in enumerate(ids)
        for d in (1, 8, 15, 22)
    ]
    head = [head[i] for i in order]
    rows = [[r[i] for i in order] for r in rows]
    if lead:
        head, rows = ["sample id", *head], [[i + 1, *r] for i, r in enumerate(rows)]
    path = tmp_path / "f.csv"
    path.write_text("\n".join(",".join(map(str, r)) for r in [head, *rows]), encoding="utf-8")
    return adf.inspect_data_source(path, v2=True)


@pytest.mark.parametrize(
    "head,ids,order,lead",
    [
        (["mouse id", "date", "body (g)", "liver (g)"], range(1, 7), (0, 1, 2, 3), False),
        (["Mouse ID", "Date", "Body (g)", "Liver (g)"], range(1, 7), (2, 1, 0, 3), False),
        (["编号", "日期", "体重 (g)", "肝重 (g)"], range(1, 7), (0, 1, 2, 3), False),
        (
            ["mouse", "date", "body (g)", "liver (g)"],
            [f"M{i}" for i in range(14)],
            (0, 1, 2, 3),
            False,
        ),
        (
            ["animal", "date", "body (g)", "liver (g)"],
            [f"M{i}" for i in range(14)],
            (0, 1, 2, 3),
            True,
        ),
    ],
)
def test_followed_objects_stay_a_time_course(tmp_path, head, ids, order, lead):
    values = _followup(tmp_path, head, ids, order, lead)
    assert r._logged_measurements(values) is None
    assert _top(tmp_path)["values"]["family"] == "trend"
