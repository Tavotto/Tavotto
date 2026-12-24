# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""列名写明角色的专业图（ADR 0178 修订 2026-12-23）：每种一个正例（真画出来、逐点核对），以及「角色说不清就不认」的反例。"""

from __future__ import annotations

import math

import pytest

from tavotto.engine import ai_data_special as S
from tests.test_ai_data_forest import ask, codes
from tests.test_ai_data_propose import commit, project  # noqa: F401

FLOW = [("a", "m", 3), ("a", "n", 1), ("b", "n", 4), ("m", "x", 3), ("n", "x", 2), ("n", "y", 3)]
EDGES = [("a", "b", 0.8), ("b", "c", -0.4), ("c", "a", 0.5), ("a", "d", 0.2)]
RADAR = [("Accuracy", 0.7, 0.9), ("Recall", 0.8, 0.85), ("Speed", 0.6, 0.7), ("Cost", 0.9, 0.5)]
BUBBLE = [(i + 1, 2.0 + i * 0.7, 5 + (i * 7) % 11) for i in range(9)]
PIE = [("a", 40), ("b", 35), ("c", 25)]


def raster():
    rows = [
        (round(0.01 + 0.05 * k + 0.003 * t, 4), f"T{t}", "A" if t < 4 else "B")
        for t in range(8)
        for k in range(5)
    ]
    return [*rows, ("", "T8", "B")]  # 没有事件的一次试验


def swarm():
    return [
        (f, round(math.sin(i * 1.7) * w, 4), round((i * 37) % 23 / 3, 3))
        for f, w in (("age", 1.0), ("dose", 0.4), ("bmi", 0.1))
        for i in range(30)
    ]


def signals(names=("C1", "C2", "C3", "C4")):
    return [
        (round(0.01 * i, 3), c, round(math.sin(i / 5 + k), 4))
        for k, c in enumerate(names)
        for i in range(60)
    ]


def ridges():
    return [
        (round(0.02 * i, 3), c, round(math.exp(-(((0.02 * i - 0.3 - 0.2 * k) / 0.1) ** 2)), 5))
        for k, c in enumerate(("Day 0", "Day 7", "Day 14"))
        for i in range(50)
    ]


def arcs():
    return [
        (round(1 - math.cos(math.pi * i / 20), 4), p, round(math.sin(math.pi * i / 20), 4), f"P{p}")
        for p in (20, 50, 80)
        for i in range(21)
    ]


CASES = {
    "bubble": (["Exposure", "Response", "Sample size"], BUBBLE),
    "event_raster": (["Time (s)", "Trial", "Condition"], raster()),
    "beeswarm": (["Feature", "SHAP value", "Feature value"], swarm()),
    "signal_stack": (["Time (s)", "Channel", "Amplitude (uV)"], signals()),
    "ridgeline": (["Score", "Visit", "Density"], ridges()),
    "radar": (["Metric", "Baseline", "Ours"], RADAR),
    "sankey": (["Source", "Target", "Value"], FLOW),
    "network": (["Source", "Target", "Weight"], EDGES),
    "curves_3d": (["Zreal", "Position (mm)", "Zimag", "Series"], arcs()),
}


@pytest.mark.parametrize("kind", CASES)
def test_named_roles_draw_the_special_figure(project, kind):
    _m, client, figs, _s = project
    header, rows = CASES[kind]
    out = ask(client, figs, header, rows)
    assert codes(out)[0] == kind
    done = commit(client, out["session"], out["items"][0]["id"]).get_json()
    assert done["data_check"] == "verified", done


def test_every_special_figure_is_covered():
    assert set(CASES) | {"pie"} == set(S.SPECIALS)


def test_pie_is_offered_last_and_only_for_a_whole(project):
    _m, client, figs, _s = project
    out = ask(client, figs, ["Part", "Share"], PIE)
    assert codes(out)[0] != "pie" and codes(out)[-1] == "pie"
    done = commit(client, out["session"], out["items"][-1]["id"]).get_json()
    assert done["data_check"] == "verified", done
    out = ask(client, figs, ["Part", "Score"], [("a", 40), ("b", 35), ("c", 12)])
    assert "pie" not in codes(out)


@pytest.mark.parametrize(
    ("kind", "header", "rows"),
    [
        ("bubble", ["Time (h)", "Response", "Count"], BUBBLE),  # 随时间变化：折线
        ("bubble", ["Exposure", "SD", "Count"], BUBBLE),  # 误差列不当纵轴
        ("bubble", ["Exposure", "Response", "Temperature"], BUBBLE),  # 第三个量不是大小
        (
            "event_raster",
            ["Time (s)", "Trial", "Value"],
            [(t, f"T{k}", t * k) for t in range(5) for k in range(4)],
        ),
        ("beeswarm", ["Feature", "Value", "Feature value"], swarm()),
        ("signal_stack", ["Time (s)", "Group", "Amplitude (uV)"], signals()),
        ("ridgeline", ["Score", "Visit", "Signal"], ridges()),
        (
            "radar",
            ["Metric", "Baseline", "Ours"],
            [("Accuracy", 0.7, 0.9), ("Params", 3e6, 5e6), ("Speed", 0.6, 0.7)],
        ),
        ("radar", ["Sample", "Baseline", "Ours"], RADAR),
        ("sankey", ["Source", "Target", "Value"], [*FLOW, ("x", "a", 1)]),  # 有环
        ("sankey", ["Source", "Target", "Value"], [*FLOW, ("a", "m", 2)]),  # 同一条流写了两遍
        ("sankey", ["Source", "Target", "Value"], [("a", "m", -3), *FLOW[1:]]),
        ("network", ["Source", "Target", "Weight"], [("a", "a", 1.0), *EDGES]),  # 自己连自己
        ("curves_3d", ["Zreal", "Offset", "Zimag", "Series"], arcs()),
    ],
)
def test_unclear_roles_keep_the_ordinary_figures(project, kind, header, rows):
    _m, client, figs, _s = project
    assert kind not in codes(ask(client, figs, header, rows))


@pytest.mark.parametrize(
    ("kind", "header", "rows"),
    [
        (
            "ridgeline",
            ["Score", "Visit", "Density A", "Density B"],
            [(*r, r[2]) for r in ridges()],
        ),
        ("ridgeline", ["Score", "Visit", "Density", "Extra"], [(*r, r[0]) for r in ridges()]),
        ("network", ["Source", "Target", "Weight", "Sign"], [(*e, 2) for e in EDGES]),
        ("network", ["Source", "Target", "Weight", "Sign"], [(*e, "up") for e in EDGES]),
        (
            "network",
            ["Source", "Target", "Weight", "Sign"],
            [(*e, 1) for e in EDGES],
        ),  # 与负权重打架
        ("network", ["Source", "Target", "Weight", "Sign"], [(*e, "") for e in EDGES]),
        ("beeswarm", ["Feature", "SHAP value", "Feature value"], [("age", 0.1, ""), *swarm()]),
    ],
)
def test_role_columns_are_never_dropped(project, kind, header, rows):
    _m, client, figs, _s = project
    assert kind not in codes(ask(client, figs, header, rows))


@pytest.mark.parametrize("signs", [(1, -1, 1, 1), ("+", "-", "positive", "正")])
def test_network_sign_column_colors_the_edges(signs):
    header = ["Source", "Target", "Weight", "Sign"]
    rows = [[a, b, str(abs(w)), str(sign)] for (a, b, w), sign in zip(EDGES, signs)]
    d = S.network_shapes(header, rows, (None, "Source", "Target", "Weight", "Sign", None, None))
    assert [s["color"] for s in d["shapes"]] == [0, 1, 0, 0]


@pytest.mark.parametrize("signs", [(1, -1, 1, 1), ("+", "-", "+", "+")])
def test_network_with_a_sign_column_is_drawn_and_verified(project, signs):
    _m, client, figs, _s = project
    header = ["Source", "Target", "Weight", "Sign"]
    out = ask(client, figs, header, [(a, b, abs(w), v) for (a, b, w), v in zip(EDGES, signs)])
    assert codes(out)[0] == "network"
    done = commit(client, out["session"], out["items"][0]["id"]).get_json()
    assert done["data_check"] == "verified", done


def test_raster_condition_without_any_event(project):
    _m, client, figs, _s = project
    header, rows = CASES["event_raster"]
    rows = [*rows, ("", "Q1", "C"), ("", "Q2", "C")]
    out = ask(client, figs, header, rows)
    assert codes(out)[0] == "event_raster"
    done = commit(client, out["session"], out["items"][0]["id"]).get_json()
    assert done["data_check"] == "verified", done


def test_picking_other_columns_leaves_the_special_figure(project):
    _m, client, figs, _s = project
    header, rows = CASES["bubble"]
    out = ask(client, figs, header, rows, answers={"x": "Response", "y": "Exposure"})
    assert "bubble" not in codes(out)


# ---- 几何
def area(points):
    return abs(
        sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(points, [*points[1:], points[0]])) / 2
    )


def test_sankey_heights_follow_the_amounts():
    header, rows = CASES["sankey"]
    d = S.sankey_shapes(header, [[str(v) for v in r] for r in rows], tuple(header))
    box = {s["name"]: s["xy"] for s in d["shapes"] if s["alpha"] == 1.0}
    high = {n: xy[0][1] - xy[2][1] for n, xy in box.items()}
    assert high == pytest.approx({"a": 4, "b": 4, "m": 3, "n": 5, "x": 5, "y": 3})
    ends = {s["name"]: s["xy"] for s in d["shapes"] if s["alpha"] < 1}
    for a, b, v in rows:
        xy = ends[f"{a} → {b}"]
        assert xy[0][1] - xy[-1][1] == pytest.approx(v)


def test_flow_layers_refuses_a_cycle():
    assert S.flow_layers([("a", "b", 1), ("b", "a", 1)]) is None
    assert S.flow_layers([("a", "b", 1), ("a", "c", 1), ("b", "c", 1)]) == {"a": 0, "b": 1, "c": 2}


def test_pie_slices_and_bubbles_are_proportional():
    d = S.pie_shapes(["n", "v"], [[n, str(v)] for n, v in PIE], ("n", "v"))
    sizes = [area(s["xy"]) for s in d["shapes"]]
    assert [round(100 * a / sum(sizes)) for a in sizes] == [40, 35, 25]
    b = S.bubble_shapes(["x", "y", "n"], [["1", "1", "4"], ["2", "2", "16"]], ("x", "y", "n", None))
    small, big = b["shapes"][0]["s"]
    assert big == pytest.approx(4 * small)


def test_stack_only_shifts():
    header, rows = CASES["signal_stack"]
    d = S.stack_shapes(header, [[str(v) for v in r] for r in rows], tuple(header))
    for shape, name in zip(d["shapes"], d["names"]):
        raw = [v for _t, c, v in rows if c == name]
        moved = {round(y - v, 6) for (_x, y), v in zip(shape["xy"], raw)}
        assert len(moved) == 1
