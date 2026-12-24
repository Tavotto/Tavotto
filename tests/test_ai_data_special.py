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


def tauc():
    """波长与能量两段不一样长；拟合只在几行上有，带隙只写一次。"""
    rows = []
    for i in range(16):
        e = round(2.4 + 0.1 * i, 2)
        rows.append(
            (
                300 + 20 * i,
                round(1 / (1 + math.exp((i - 5) / 1.5)), 4),
                e if i < 12 else "",
                round(max(0.0, e - 2.9) ** 2 * 4 + 0.01, 4) if i < 12 else "",
                round(2 * (e - 3.0), 3) if 6 <= i < 10 else "",
                3.0 if i == 0 else "",
            )
        )
    return rows


TAUC = [
    "Wavelength (nm)",
    "Absorbance (a.u.)",
    "Photon energy (eV)",
    "Tauc value",
    "Tauc fit",
    "Band gap (eV)",
]


def ridges_at():
    """每个条件有自己的位置、两列密度，定位点每个条件一个。"""
    return [
        (n, at, x, y, round(y * 0.7, 5), 0.5 if i == 0 else "")
        for (n, at) in (("Day 0", 0), ("Day 7", 7), ("Day 14", 14))
        for i, (x, m, y) in enumerate(r for r in ridges() if r[1] == n)
    ]


RIDGES_AT = ["Visit", "Time (day)", "Score", "Solid density", "Dashed density", "Focal X"]


def genes(n=60):
    """`(基因, 平均表达量, 对数差异倍数, P 值, 校正后 P 值, 类别)`。"""
    rows = []
    for i in range(n):
        fc = round(3 * math.sin(i * 1.3), 3)
        p = round(10 ** (-1.4 * abs(fc)) * 0.9, 8)
        kind = "NS" if abs(fc) < 1 else ("Up" if fc > 0 else "Down")
        rows.append((f"G{i}", 100 + i * 3, fc, p, min(1, round(p * 1.1, 8)), kind))
    return rows


DESEQ = ["gene", "baseMean", "log2FoldChange", "pvalue", "padj", "Significance"]


CASES = {
    "volcano": (DESEQ, genes()),
    "bubble": (["Exposure", "Response", "Sample size"], BUBBLE),
    "event_raster": (["Time (s)", "Trial", "Condition"], raster()),
    "beeswarm": (["Feature", "SHAP value", "Feature value"], swarm()),
    "signal_stack": (["Time (s)", "Channel", "Amplitude (uV)"], signals()),
    "ridgeline": (["Score", "Visit", "Density"], ridges()),
    "radar": (["Metric", "Baseline", "Ours"], RADAR),
    "sankey": (["Source", "Target", "Value"], FLOW),
    "network": (["Source", "Target", "Weight"], EDGES),
    "tauc": (TAUC, tauc()),
    "ridges_3d": (RIDGES_AT, ridges_at()),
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


GROUPED = [(*r, {"age": "body", "bmi": "body", "dose": "drug"}[r[0]]) for r in swarm()]
SECOND = {  # 蜂群排第一，组合图紧跟在后
    "shap_dashboard": (
        "beeswarm",
        ["Feature", "SHAP value", "Feature value", "Feature group"],
        GROUPED,
    ),
}


@pytest.mark.parametrize("kind", SECOND)
def test_the_fuller_version_comes_second(project, kind):
    _m, client, figs, _s = project
    top, header, rows = SECOND[kind]
    out = ask(client, figs, header, rows)
    assert codes(out) == [top, kind]
    done = commit(client, out["session"], out["items"][1]["id"]).get_json()
    assert done["data_check"] == "verified", done


@pytest.mark.parametrize(
    "drop", [("Wavelength (nm)", "Absorbance (a.u.)"), ("Tauc fit",), ("Band gap (eV)",)]
)
def test_tauc_draws_only_what_the_table_gives(project, drop):
    _m, client, figs, _s = project
    keep = [i for i, c in enumerate(TAUC) if c not in drop]
    rows = [r for r in ([row[i] for i in keep] for row in tauc()) if any(v != "" for v in r)]
    out = ask(client, figs, [TAUC[i] for i in keep], rows)
    assert codes(out) == ["tauc"]
    done = commit(client, out["session"], out["items"][0]["id"]).get_json()
    assert done["data_check"] == "verified", done


def test_every_special_figure_is_covered():
    assert set(CASES) | {"pie", "offset_lines"} | set(SECOND) == set(S.SPECIALS)


def spectra(n=3, points=60, down=False):
    rows = []
    for i in range(points):
        x = 20 + i if not down else 4000 - 10 * i
        rows.append((x, *(50 + k * 7 + 90 / (1 + (i - 20 - k) ** 2) for k in range(n))))
    return rows


XRD = ["2Theta (deg)", "A Intensity (a.u.)", "B Intensity (a.u.)", "C Intensity (a.u.)"]


@pytest.mark.parametrize(
    ("header", "rows", "inverted"),
    [
        (XRD, spectra(), False),
        (["Raman shift (cm-1)", "A Intensity", "B Intensity"], spectra(2), False),
        (
            ["Wavenumber (cm-1)", *(f"{t} C Transmittance (%)" for t in range(30, 110, 10))],
            spectra(8, down=True),
            True,
        ),
    ],
)
def test_spectra_can_be_shifted_apart(project, header, rows, inverted):
    _m, client, figs, _s = project
    out = ask(client, figs, header, rows)
    assert codes(out)[0] != "offset_lines" and codes(out)[-1] == "offset_lines"
    done = commit(client, out["session"], out["items"][-1]["id"]).get_json()
    assert done["data_check"] == "verified", done
    script = (figs / done["script"]).read_text(encoding="utf-8")
    assert ("invert_xaxis" in script) is inverted


@pytest.mark.parametrize(
    ("header", "rows"),
    [
        (["Time (h)", *XRD[1:]], spectra()),  # 要比高低的曲线
        (["2Theta (deg)", "A Intensity (a.u.)", "Temperature (K)"], spectra(2)),  # 不是同一个量
        (["2Theta (deg)", "A Intensity (a.u.)"], spectra(1)),
        (XRD, spectra(points=20)),
        (XRD, [(x, a, b, 50 + c / 1e4) for x, a, b, c in spectra()]),  # 有一条会被压平
        (["2Theta (deg)", "A Intensity", "A Intensity Fit"], spectra(2)),  # 实测与拟合要叠着看
    ],
)
def test_shifting_is_not_offered_otherwise(project, header, rows):
    _m, client, figs, _s = project
    assert "offset_lines" not in codes(ask(client, figs, header, rows))


UNIT_ROW = ["Wavelength", "A Intensity", "B Intensity"]


def test_units_row_must_match_before_shifting(project):
    _m, client, figs, _s = project
    out = ask(client, figs, UNIT_ROW, [("nm", "mV", "V"), *spectra(2)])
    assert "offset_lines" not in codes(out)


def test_units_row_unit_labels_the_scale_bar(project):
    _m, client, figs, _s = project
    out = ask(client, figs, UNIT_ROW, [("nm", "mV", "mV"), *spectra(2)])
    assert codes(out)[-1] == "offset_lines"
    done = commit(client, out["session"], out["items"][-1]["id"]).get_json()
    assert done["data_check"] == "verified", done
    script = (figs / done["script"]).read_text(encoding="utf-8")
    assert "' + 'mV').strip()" in script


def test_shifting_only_moves_the_lines():
    header, rows = XRD, spectra()
    out = S.offset_shapes(header, [[str(v) for v in r] for r in rows], tuple(header))
    for k, sh in enumerate(out["shapes"], 1):
        moved = {round(y - row[k], 9) for (_x, y), row in zip(sh["xy"], rows)}
        assert len(moved) == 1
    heights = [[y for _x, y in s["xy"]] for s in out["shapes"]]
    tops = [(min(h), max(h)) for h in heights]
    assert all(lower[1] < upper[0] for upper, lower in zip(tops, tops[1:]))  # 互不遮挡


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
        ("tauc", [*TAUC[:3], "Signal", "Fit", TAUC[5]], tauc()),  # 没有一列叫 Tauc
        ("tauc", [*TAUC[:5], "Notes"], tauc()),  # 多出一列说不清的
        (
            "tauc",
            TAUC,
            [(*r[:3], "" if i == 3 else r[3], *r[4:]) for i, r in enumerate(tauc())],
        ),  # 能量有、Tauc 值缺
        (
            "tauc",
            TAUC,
            [(*r[:5], 3.0 + i % 2 if i < 4 else "") for i, r in enumerate(tauc())],
        ),  # 带隙写了两个数
        ("ridges_3d", ["Score", "Visit", "Density"], ridges()),  # 没有位置
        ("shap_dashboard", ["Feature", "Value", "Feature value"], swarm()),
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


def test_ridges_3d_with_several_focal_points_in_one_condition(project):
    _m, client, figs, _s = project
    header, rows = CASES["ridges_3d"]
    rows = [(*r[:5], 0.5 if i in (0, 1) else r[5]) for i, r in enumerate(rows)]
    out = ask(client, figs, header, rows)
    assert codes(out)[0] == "ridges_3d"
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


def test_shap_dashboard_shares_add_up_and_follow_importance():
    header = ["Feature", "SHAP value", "Feature value", "Feature group"]
    rows = [[str(v) for v in r] for r in GROUPED]
    d = S.shap_shapes(header, rows, tuple(header))
    mean = {
        f: sum(abs(float(r[1])) for r in rows if r[0] == f) / sum(r[0] == f for r in rows)
        for f in ("age", "dose", "bmi")
    }
    assert d["names"] == sorted(mean, key=lambda f: -mean[f])
    bars = {s["name"]: s["xy"][1][0] for s in d["shapes"] if s["ax"] == 0}
    assert bars == pytest.approx(mean)
    share = dict(d["groups"])
    assert sum(share.values()) == pytest.approx(100)
    assert share["drug"] == pytest.approx(100 * mean["dose"] / sum(mean.values()))


def test_a_feature_in_two_groups_leaves_out_the_dashboard(project):
    """写了分组却画不成环：不给组合图，不悄悄丢掉分组。"""
    _m, client, figs, _s = project
    rows = [(*r[:3], "body" if i % 2 else "drug") for i, r in enumerate(GROUPED)]
    out = ask(client, figs, ["Feature", "SHAP value", "Feature value", "Feature group"], rows)
    assert codes(out) == ["beeswarm"]


def test_shap_dashboard_without_groups_has_no_ring(project):
    _m, client, figs, _s = project
    header, rows = CASES["beeswarm"]
    out = ask(client, figs, header, rows)
    assert codes(out) == ["beeswarm", "shap_dashboard"]
    done = commit(client, out["session"], out["items"][1]["id"]).get_json()
    assert done["data_check"] == "verified", done


def test_volcano_uses_the_adjusted_p_and_greys_the_unchanged_class():
    out = S.volcano_shapes(
        DESEQ, [[str(v) for v in r] for r in genes()], ("log2FoldChange", "Significance", "padj")
    )
    assert out["names"][0] == "NS" and [s["color"] for s in out["shapes"]] == [None, 0, 1]
    first = next(r for r in genes() if r[5] == "NS")
    assert out["shapes"][0]["xy"][0] == pytest.approx((first[2], -math.log10(first[4])))


def split_by_class(rows):
    """「−log10 P」按类别拆成三列、每行只填一列（两层表头拼出的列名）。"""
    names = ["Shared", "q < 0.01", "q > 0.01"]
    out = []
    for i, r in enumerate(rows):
        cells = [""] * 3
        cells[i % 3] = round(-math.log10(r[3]), 4)
        out.append((r[0], r[2], *cells))
    return ["Gene", "Log2 FC", *(f"{n} · Neg Log10P" for n in names)], out


def test_volcano_reads_significance_split_into_one_column_per_class(project):
    _m, client, figs, _s = project
    header, rows = split_by_class(genes())
    out = ask(client, figs, header, rows)
    assert codes(out)[0] == "volcano"
    done = commit(client, out["session"], out["items"][0]["id"]).get_json()
    assert done["data_check"] == "verified", done
    rows[4] = (*rows[4][:2], 1.0, 2.0, "")  # 一行填了两列：不是拆开的同一个量
    assert "volcano" not in codes(ask(client, figs, header, rows))


@pytest.mark.parametrize(
    ("col", "change"),
    [
        (2, abs),  # 差异倍数没有负值
        (3, lambda p: p * 100),  # 不是 P 值
        (3, lambda p: 0 if p < 1e-4 else p),  # 取不了对数
    ],
)
def test_volcano_needs_signed_changes_and_real_p_values(project, col, change):
    _m, client, figs, _s = project
    rows = [[*r[:4]] for r in genes()]
    for r in rows:
        r[col] = change(r[col])
    out = ask(client, figs, DESEQ[:4], rows)
    assert "volcano" not in codes(out) if out.get("items") else True
