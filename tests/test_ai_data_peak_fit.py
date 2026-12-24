# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""分峰拟合图（ADR 0178 修订 2026-12-23）：四种角色齐了才认；峰列含不含背景由包络线来证，说不清就按原值画线、不填充。"""

from __future__ import annotations

import math

import pytest

from tavotto.engine import ai_data_conventions as C
from tests.test_ai_data_forest import ask, codes
from tests.test_ai_data_propose import commit, project  # noqa: F401


@pytest.mark.parametrize(
    ("cols", "want"),
    [
        (
            ["Raw Counts", "Background", "Fit Envelope", "Peak C-C", "Peak C-O", "Residual"],
            ("Raw Counts", "Background", "Fit Envelope", ("Peak C-C", "Peak C-O")),
        ),
        (["原始", "背景", "包络线", "峰1"], ("原始", "背景", "包络线", ("峰1",))),
        (["cps", "bg", "envelope", "C 1s"], ("cps", "bg", "envelope", ("C 1s",))),
        (["Raw", "Background", "Envelope", "Residual"], None),  # 没有峰
        (["Raw", "Envelope", "Peak 1"], None),  # 没有背景
        (["Raw", "Background", "Peak 1", "Peak 2"], None),  # 没有包络线
        (["Raw", "Counts", "Background", "Envelope", "Peak 1"], None),  # 两列原始，分不清
        (["Total cost", "Background check", "Rawlings", "Fitness"], None),
    ],
)
def test_peak_columns(cols, want):
    assert C.peak_columns(cols) == want


def spectrum(kind, n=81):
    rows = []
    for i in range(n):
        x = 292 - i * 0.12
        bg = 1000 + 5 * i
        p1, p2 = (h * math.exp(-(((x - c) / 0.8) ** 2)) for h, c in ((4000, 284.8), (1500, 288)))
        env = bg + p1 + p2
        off = {"relative": 0.0, "absolute": bg, "neither": 0.3 * bg}[kind]
        rows.append(
            tuple(round(v, 4) for v in (x, env + 20 * (-1) ** i, bg, env, p1 + off, p2 + off))
        )
    return rows


HEADER = ["Binding Energy (eV)", "Raw", "Background", "Envelope", "C-C", "C-O"]


@pytest.mark.parametrize(
    ("kind", "code", "raised", "filled"),
    [
        ("relative", "peak_fit_raised", True, True),
        ("absolute", "peak_fit", False, True),
        ("neither", "peak_fit", False, False),
    ],
)
def test_the_envelope_tells_whether_peaks_include_the_background(
    project, kind, code, raised, filled
):
    _m, client, figs, _s = project
    out = ask(client, figs, HEADER, spectrum(kind))
    assert codes(out)[0] == code
    assert out["roles"]["y"] == HEADER[1:]
    done = commit(client, out["session"], out["items"][0]["id"]).get_json()
    assert done["data_check"] == "verified", done
    (path,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    script = path.read_text("utf-8")
    assert ("base=(YS[1], 3)" in script) is raised
    assert ("fill_between" in script) is filled
    assert "invert_xaxis" in script and "DRAW = ['points', 'line'" in script


def test_relation_needs_a_clear_answer():
    bg, peak = [0.0] * 20, [math.exp(-(((i - 10) / 4) ** 2)) for i in range(20)]
    assert C.peak_relation(bg, peak, [peak]) is None  # 背景是 0：两种读法一样，分不清
    assert C.peak_relation([1.0] * 20, [1.0] * 20, [[0.0] * 20]) is None  # 没有峰


def test_a_missing_background_point_leaves_a_gap_not_a_drop():
    from tavotto.engine import ai_data_template as T

    d = T.trend_data(
        ["x", "raw", "bg", "env", "p"],
        [["1", "9", "5", "9", "4"], ["2", "9", "", "9", "4"]],
        "x",
        ["raw", "bg", "env", "p"],
        None,
        None,
        None,
        False,
        base=("bg", 3),
    )
    _xs, vals = T.trend_pool(d, "", "", "p")
    assert vals[0] == 9.0 and math.isnan(vals[1])
    assert T.trend_pool(d, "", "", "env")[1] == [9.0, 9.0]


def test_an_axis_that_goes_back_and_forth_is_left_alone(project):
    _m, client, figs, _s = project
    rows = spectrum("relative")
    rows[10], rows[11] = rows[11], rows[10]
    assert not {"peak_fit", "peak_fit_raised"} & set(codes(ask(client, figs, HEADER, rows)))


def test_picking_fewer_curves_brings_the_usual_figure_back(project):
    _m, client, figs, _s = project
    out = ask(client, figs, HEADER, spectrum("relative"), answers={"y": ["Raw", "Envelope"]})
    assert out["roles"]["y"] == ["Raw", "Envelope"]
    assert not {"peak_fit", "peak_fit_raised"} & set(codes(out))


def test_no_horizontal_axis_is_not_overridden(project):
    _m, client, figs, _s = project
    answers = {"x": "none", "y": "unsure"}
    out = ask(client, figs, HEADER, spectrum("relative"), answers=answers)
    assert not {"peak_fit", "peak_fit_raised"} & set(codes(out))
    assert (out["roles"] or {}).get("x") != HEADER[0]
