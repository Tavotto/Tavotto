# ruff: noqa: F811 - project 是测试夹具
"""以小表独立重算每段均值、样本 SD、SEM、n，核对预览、导出脚本和用户选择。"""

from __future__ import annotations

import math

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as recipe
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book, read

MERGES = ("A1:C1", "D1:F1")


def panels():
    rows = [
        ["Density of outer layer (#cells per ml)", None, None, "Density of inner layer (per ml)"],
        [None, "A", "B", None, "A", "B"],
        [None, 1, 3, None, 2, 4],
        [None, 3, 4, None, 4, 5],
        [None, None, 5, None, None, 6],
    ]
    for name, a, b in (
        ("Mean", 2, 4),
        ("Std. Deviation", math.sqrt(2), 1),
        ("Std. Error of Mean", 1, 1 / math.sqrt(3)),
    ):
        inc = 1 if name == "Mean" else 0
        rows.append([name, a, b, name, a + inc, b + inc])
    return rows


def measurements():
    tail = ["n_1", "n_2", "n_3", "Average", "SE"]
    return [
        ["Study"],
        ["Signal (mV)", *tail],
        ["Control", 2, 4, None, 3, 1],
        ["Drug", 3, 4, 5, 4, 1 / math.sqrt(3)],
        ["Another assay"],
        ["Delay (ms)", *tail],
        ["Drug", 6, 7, 8, 7, 1 / math.sqrt(3)],
        ["Control", 5, 7, None, 6, 1],
    ]


def treatments():
    tail = ["ID", "Stress (Pa)", "Stress avg", "Stress std", "N"]
    return [
        ["Condition", *tail],
        ["Control", 8, 3, 4, math.sqrt(2), 2],
        [None, 9, "NA"],
        [None, 10, 5],
        ["Drug (mg)", *tail],
        [2, 21, 1, 2, math.sqrt(2), 2],
        [None, 22, 3],
        [4, 25, 5, 6, math.sqrt(2), 2],
        [None, 27, 7],
    ]


@pytest.mark.parametrize("kind", ["panels", "rows", "conditions"])
def test_only_raw_observations_and_revalidated_spread(project, kind):
    _m, client, figs, _s = project
    data = figs / "data"
    data.mkdir(exist_ok=True)
    inputs = {
        "panels": (panels(), MERGES, 10, 4),
        "rows": (measurements(), (), 5, 2),
        "conditions": (treatments(), (), 6, 3),
    }
    table, merges, n, k = inputs[kind]
    p = book(data, table, merges)
    s = read(p)
    assert s.sections == kind
    out = propose(client, table=p.name, render="lazy", understand=False).get_json()
    top = out["items"][0]
    assert top["title_code"] == "points_mean"
    assert top["error"] == ("sd" if kind == "conditions" else "sem")
    assert top["facts"]["drawn"] == n and top["facts"]["groups"] == k
    assert top["facts"]["skipped_missing"] == int(kind == "conditions")
    assert not any(item.get("reading") for item in out["items"])
    if kind == "rows":
        assert s.row_numbers == [3, 4, 7, 8]
        assert [i["quantity"] for i in out["items"]] == ["Signal (mV)", "Delay (ms)"]
        assert all(i["facts"]["drawn"] == 5 for i in out["items"])
        assert all(c.startswith("Delay (ms) · ") for c in out["items"][1]["values"]["y"])
    if kind == "panels":
        assert s.section_details == ("Density (#cells per ml)",)
        assert s.row_numbers == [3, 4, 5] * 2
        assert s.rows[3] == ["inner layer", "2", "4"]
        assert top["values"]["y"] == ["A", "B"]
    if kind == "conditions":
        assert [r[0] for r in s.rows] == ["Control"] * 3 + ["Drug (mg) = 2"] * 2 + [
            "Drug (mg) = 4"
        ] * 2
        assert top["values"]["x"] == "Condition" and top["values"]["y"] == ["Stress (Pa)"]
    result = commit(client, out["session"], top["id"]).get_json()
    assert result["task"]["outcome"] == "completed", result
    assert result["data_check"] != "mismatch"


def test_runtime_rechecks_each_panel_and_does_not_override_picks(tmp_path, monkeypatch):
    src = panels()
    path = book(tmp_path, src, MERGES)
    s = read(path)
    mod = runtime(tmp_path, monkeypatch)
    assert mod.read_sections_xlsx(path, "Raw", "panels") == (s.columns, s.rows)
    one = read(path, region="B2:C5")
    assert one.sections is None and one.columns == ["A", "B"]
    out = recipe.default_candidates(
        adf.profile_folder(tmp_path),
        table=path.name,
        sheet="Raw",
        values=s,
        confirmed=recipe.Confirmed(),
        picks={"y": "B", "x": "none", "group": "Panel"},
    )
    assert out.items[0].recipe.y == ("B",) and not out.items[0].recipe.stack
    src[-1][5] = 3
    book(tmp_path, src, MERGES)
    with pytest.raises(ValueError, match="data_header_invalid"):
        mod.read_sections_xlsx(path, "Raw", "panels")


@pytest.mark.parametrize(
    "make,merges,i,j,wrong",
    [
        (panels, MERGES, 0, 3, "Density of inner layer (per L)"),
        (panels, MERGES, 1, 4, "Other group"),
        (panels, MERGES, 5, 1, 2.5),
        (panels, MERGES, 7, 5, 1),
        (measurements, (), 7, 0, "Unknown"),
        (measurements, (), 6, 5, 0.8),
        (measurements, (), 5, 0, "Signal (mV)"),
        (measurements, (), 1, 3, "n_1"),
        (treatments, (), 1, 5, 3),
        (treatments, (), 2, 2, "below limit"),
        (treatments, (), 5, 3, 3),
        (treatments, (), 7, 0, 2),
    ],
)
def test_reject_inconsistent_sections(make, merges, i, j, wrong):
    src = make()
    header = [(1, 0, 2), (1, 3, 5)] if merges else []

    def check():
        width = max(map(len, src))
        table = [
            ["" if c is None else str(c) for c in row] + [""] * (width - len(row)) for row in src
        ]
        return adf.measured_sections(table, list(range(1, len(src) + 1)), header)

    assert check()
    src[i][j] = wrong
    assert check() is None
