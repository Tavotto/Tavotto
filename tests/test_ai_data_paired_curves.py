# ruff: noqa: F811 - project 是测试夹具
"""实测和理论表、并排的两条带误差曲线各自按原始横坐标取值。"""

from __future__ import annotations

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_recipe as recipe,
    ai_data_template as template,
)
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book, read


def model_data():
    def names(label):
        return [None, *([f"{label}(red)", f"{label}(blue)"] * 2)]

    def data(x, y):
        return [x, y, y + 1, 2 * y, 2 * (y + 1)]

    head = ["Volume (mL)", "C (g/L)", "C (g/L)", "CR", "CR"]
    return [
        [*names("Theory"), None, *names("Measured")],
        [*head, None, *head],
        *[[*data(k / 10, k + 1), None, *(data(k / 7, k + 2) if k < 5 else [])] for k in range(8)],
    ]


def test_model_draws_measured_points_and_supplied_curves_on_distinct_grids(
    project, tmp_path, monkeypatch
):
    _m, client, figs, _s = project
    folder = figs / "data"
    folder.mkdir(exist_ok=True)
    rows = model_data()
    p = book(folder, rows)
    s = read(p)
    assert s.sections == "model" and s.columns == ["Volume (mL)", "C (g/L)", "CR", "Series"]
    assert [r[0] for r in s.rows[:8]] != [r[0] for r in s.rows[16:21]]
    prof = adf.profile_folder(folder)
    found = recipe.default_candidates(
        prof, table=p.name, sheet="Raw", confirmed=recipe.Confirmed(), values=s
    )
    r = found.items[0].recipe
    assert template._series_draw(r, s) == ["line", "line", "points", "points"]
    assert r.group == "Series" and r.y == ("CR",)
    out = propose(client, table=p.name, render="lazy", understand=False).get_json()
    assert [v["quantity"] for v in out["items"]] == ["CR", "C (g/L)"]
    assert out["items"][0]["facts"]["drawn"] == 26
    assert (
        commit(client, out["session"], out["items"][0]["id"]).get_json()["data_check"] == "verified"
    )
    mod = runtime(tmp_path, monkeypatch)
    assert mod.read_sections_xlsx(p, "Raw", "model") == (s.columns, s.rows)
    rows[4][-1] += 1
    with pytest.raises(ValueError, match="data_header_invalid"):
        mod.read_sections_xlsx(book(folder, rows), "Raw", "model")


def pair():
    return [
        ["First", None, None, None, "Second"],
        ["t (s)", "q(t)", "dq(t)", None, "t (s)", "q(t)", "dq(t)"],
        *[[i / 10, v, 0.1, None, i / 3, v + 1, 0.3] for i, v in enumerate([1, 2, 1, 3, 2, 1])],
        [None, None, None, None, 3, 1.2, 0.2],
    ]


MERGES = ("A1:C1", "E1:G1")


def test_supplied_width_is_not_silently_called_sd_or_sem(project):
    _m, client, figs, _s = project
    folder = figs / "data"
    folder.mkdir(exist_ok=True)
    p = book(folder, pair(), MERGES)
    s = read(p)
    assert s.stated_errors == (("dq(t)", "q(t)"),)
    out = propose(client, table=p.name, render="lazy", understand=False).get_json()
    top = out["items"][0]
    assert top["title_code"] == "line_err" and top["error"] == "unknown"
    assert top["facts"]["drawn"] == 13 and top["facts"]["groups"] == 2
    assert not any(i["title_code"] == "scatter_fit" for i in out["items"])
    assert commit(client, out["session"], top["id"]).get_json()["data_check"] != "mismatch"


@pytest.mark.parametrize(
    "make,i,j,value",
    [
        (pair, 2, 2, -1),
        (pair, 1, 6, "Other"),
        (pair, 3, 0, 0),
        (model_data, 0, 7, "Theory(red)"),
        (model_data, 4, 6, None),
        (model_data, 6, 3, 5),
    ],
)
def test_misaligned_curves_are_not_combined(make, i, j, value):
    src = make()
    merges = [(1, 0, 2), (1, 4, 6)] if make is pair else []

    def result():
        n = max(map(len, src))
        t = [["" if v is None else str(v) for v in row] + [""] * (n - len(row)) for row in src]
        return adf.measured_sections(t, list(range(1, len(t) + 1)), merges)

    assert result()
    src[i][j] = value
    assert not result()
