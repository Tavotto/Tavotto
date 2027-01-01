"""`test_ai_data_drawn_facts.py` 的续篇：特殊图、生存曲线、分箱误差、按个体等权、分面、大表缩减（ADR 0178 修订 2026-12-30）。

规矩相同：一侧只用标准库读原始 CSV 另算，不调用产品的取数、几何、汇总函数；另一侧是生成的脚本在真 matplotlib 里画完之后的图元。
特殊图不照抄几何公式，查的是读者从图上读到的东西：面积比、圆心角、连线从哪到哪、名字写在谁旁边。
"""

from __future__ import annotations

import csv
import json
import math
import os
import random
import re
import statistics
import subprocess
from fractions import Fraction

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_recipe as R,
    ai_data_template as T,
)
from tests.test_ai_data_drawn_facts import (
    T_ROUNDING,
    close,
    near,
    outside,
    raw,
    runs,
    spread_of,
)
from tests.test_ai_data_template import WORKER_PY, mk, needs_worker, write_rendered

SEEDS = range(6)
SPECIAL = "bubble event_raster beeswarm shap_dashboard signal_stack ridgeline offset_lines radar sankey network pie curves_3d ridges_3d tauc volcano".split()
KINDS = [
    *SPECIAL,
    *"survival bins unit_bars unit_trend facet_bars facet_dots facet_lines facet_scatter large_line large_scatter".split(),
]

PROBE = r"""
import json, runpy, sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import to_hex, to_rgba_array

plt.Figure.savefig = lambda *a, **k: None
num = lambda a: [[None if v != v else float(v) for v in row] for row in np.ma.filled(np.ma.asarray(a, float), np.nan)]
hexes = lambda c: sorted({to_hex(v) for v in to_rgba_array(c)})

def legend(leg):
    out = []
    for t, h in zip(leg.get_texts(), leg.legend_handles):
        size = [float(v) for v in h.get_sizes()] if hasattr(h, "get_sizes") else []
        out.append([t.get_text(), hexes(h.get_color() if hasattr(h, "get_color") else h.get_facecolor()), size])
    return out

def look(ax):
    d = {"title": ax.get_title(), "scale": [ax.get_xscale(), ax.get_yscale()], "xlim": ax.get_xlim(), "ylim": ax.get_ylim(),
         "xlabel": ax.get_xlabel(), "ylabel": ax.get_ylabel(), "lines": [], "points": [], "polys": [], "segs": [], "errors": [], "bars": [], "texts": [], "arrows": []}
    d["zlabel"] = ax.get_zlabel() if hasattr(ax, "get_zlabel") else ""
    for l in ax.lines:
        xy = np.transpose(l.get_data_3d()) if hasattr(l, "get_data_3d") else l.get_xydata()
        d["lines"].append({"label": l.get_label(), "xy": num(xy), "color": to_hex(l.get_color()), "ls": l.get_linestyle(), "lw": l.get_linewidth(), "draw": l.get_drawstyle(), "marker": str(l.get_marker())})
    for c in ax.collections:
        n = type(c).__name__
        if n == "PathCollection":
            a = c.get_array()
            d["points"].append({"label": c.get_label(), "xy": num(c.get_offsets()), "s": [float(v) for v in c.get_sizes()], "c": None if a is None else [float(v) for v in a], "clim": c.get_clim(), "colors": hexes(c.get_facecolor())})
        elif "Poly" in n or n == "FillBetweenPolyCollection":
            d["polys"].append({"label": c.get_label(), "xy": [num(p.vertices) for p in c.get_paths()], "colors": hexes(c.get_facecolor())})
        elif n == "LineCollection":
            d["segs"].append({"label": c.get_label(), "xy": [num(s) for s in c.get_segments()], "colors": hexes(c.get_color())})
    for k in ax.containers:
        if type(k).__name__ == "ErrorbarContainer":
            d["errors"].append({"label": k.get_label(), "xy": [num(s) for col in k.lines[2] for s in col.get_segments()]})
        elif type(k).__name__ == "BarContainer":
            d["bars"].append({"label": k.get_label(), "xy": [[b.get_x(), b.get_x() + b.get_width(), b.get_y(), b.get_y() + b.get_height()] for b in k]})
    for t in ax.texts:
        patch = getattr(t, "arrow_patch", None)
        if patch is not None:
            d["arrows"].append({"xy": [float(v) for v in t.xy], "color": to_hex(patch.get_edgecolor())})
        elif t.get_text():
            d["texts"].append([t.get_text(), *[float(v) for v in t.get_position()]])
    for n in "xyz":
        axis = getattr(ax, n + "axis", None)
        d[n + "ticks"] = [] if axis is None else [[float(p), t.get_text()] for p, t in zip(axis.get_ticklocs(), axis.get_ticklabels())]
    d["legend"] = legend(ax.get_legend()) if ax.get_legend() else []
    return d

out = {}
for case in json.load(sys.stdin):
    sys.path.insert(0, case["dir"])
    runpy.run_path(case["dir"] + "/fig.py")["main"]()
    sys.path.pop(0)
    fig = plt.gcf()
    fig.canvas.draw()
    out[case["id"]] = {"axes": [look(a) for a in fig.axes if a.get_visible()], "legend": [e for g in fig.legends for e in legend(g)]}
    plt.close("all")
print("JSON:" + json.dumps(out, default=float))
"""


# --------------------------------------------------------------------------- 随机的表
def weave(r, blocks):
    """几段各自有先后的行，随机穿插：段内的先后不变。"""
    blocks = [list(b) for b in blocks]
    out = []
    while any(blocks):
        out.append(r.choice([b for b in blocks if b]).pop(0))
    return out


def table(kind, seed):
    """`(列名, 行, 配方 | None)`；特殊图与分箱误差的配方由产品认表得到。"""
    r = random.Random(f"{kind}-{seed}")
    unit = r.choice([1e-3, 1, 250])

    def value(lo=1.0, hi=9.0):
        return round(r.uniform(lo, hi) * unit, 9)

    how = ("mean_sd", "mean_sem", "mean_ci95", "median_iqr")[seed % 4]
    names = r.sample(["wt", "ko", "resc", "oe", "mock"], 4)
    if kind == "bubble":
        rows = [
            [value(), value(-5, 5), r.randint(3, 90), a]
            for a in names[:3]
            for _ in range(r.randint(3, 6))
        ]
        r.shuffle(rows)
        return ["Exposure", "Response", "Sample size", "Arm"], rows, None
    if kind == "event_raster":
        rows = []
        for a in names[:3]:
            trials = [f"T{i}" for i in r.sample(range(20), r.randint(3, 5))]  # 两种条件里可以重号
            for t in trials:
                rows += [[round(r.uniform(-0.5, 1.5), 4), t, a] for _ in range(r.randint(2, 6))]
            rows.append(["", "T99", a])  # 一个事件都没有的试次
        r.shuffle(rows)
        return ["Time (s)", "Trial", "Condition"], rows, None
    if kind in ("beeswarm", "shap_dashboard"):
        rows = [
            [f, round(r.gauss(0, w), 4), value(), g]
            for f, w, g in (
                ("age", 1.0, "clin"),
                ("dose", 0.3, "drug"),
                ("bmi", 0.1, "clin"),
                ("sex", 2.0, "clin"),
            )
            for _ in range(r.randint(20, 40))
        ]
        r.shuffle(rows)
        cols = ["Feature", "SHAP value", "Feature value", "Feature group"]
        return (
            (cols, rows, None)
            if kind == "shap_dashboard"
            else (cols[:3], [q[:3] for q in rows], None)
        )
    if kind in ("signal_stack", "ridgeline"):
        lo = -9 if kind == "signal_stack" else 0
        blocks = [
            [[round(0.02 * i, 3), c, value(lo, 9)] for i in range(r.randint(20, 30))] for c in names
        ]
        cols = ["Time (s)", "Channel", "Amplitude (uV)"]
        if kind == "ridgeline":
            cols = ["Score", "Visit", "Density"]
        return cols, weave(r, blocks), None
    if kind == "offset_lines":
        cols = [f"{n} Absorbance (a.u.)" for n in ("PEI", "PAA", "Blend")]
        xs = [400 + 10 * i for i in range(40)]
        rows = [[x, *(value(k, 9) for k in range(3))] for x in (xs if seed % 2 else xs[::-1])]
        return ["Wavenumber (cm-1)", *cols], rows, None
    if kind == "radar":
        rows = [
            [m, value(), value(), value()] for m in ("Accuracy", "Recall", "Speed", "Cost", "Size")
        ]
        r.shuffle(rows)
        return ["Metric", *names[:3]], rows, None
    if kind == "sankey":
        tiers = [["a1", "a2", "a3"], ["b1", "b2"], ["c1", "c2", "c3"]]
        pairs = {(a, r.choice(tiers[1])) for a in tiers[0]}
        pairs |= {(b, c) for b in tiers[1] for c in r.sample(tiers[2], 2)}
        pairs |= {(r.choice(tiers[0]), r.choice(tiers[2]))}  # 跳过一层
        rows = [[a, b, value()] for a, b in sorted(pairs)]
        r.shuffle(rows)
        return ["Source", "Target", "Value"], rows, None
    if kind == "network":
        nodes = [f"n{i}" for i in range(r.randint(5, 8))]
        rows = []
        for p in ("early", "late"):
            for _ in range(r.randint(5, 9)):
                a, b = r.sample(nodes, 2)
                if [p, a, b] not in [q[:3] for q in rows]:
                    rows.append([p, a, b, round(r.choice([-1, 1]) * r.uniform(0.1, 1), 3)])
        rows += [["early", "n0", "n1", 0.7], ["early", "n1", "n0", -0.3]]  # 一来一回
        rows = list({tuple(q[:3]): q for q in rows}.values())
        r.shuffle(rows)
        if seed % 2:  # 权重只写大小，正负另有一列
            rows = [[*q[:3], abs(q[3]), "negative" if q[3] < 0 else "positive"] for q in rows]
            return ["Period", "Source", "Target", "Weight", "Sign"], rows, None
        return ["Period", "Source", "Target", "Weight"], rows, None
    if kind == "pie":
        cuts = sorted(r.sample(range(5, 95, 5), 3))
        parts = [b - a for a, b in zip([0, *cuts], [*cuts, 100])]
        return ["Part", "Share"], [[n, v] for n, v in zip(names, parts)], None
    if kind == "curves_3d":
        at = dict(zip(names[:3], r.sample(range(10, 90), 3)))
        blocks = [[[value(), p, value(), n] for _ in range(15)] for n, p in at.items()]
        return ["Zreal", "Position (mm)", "Zimag", "Series"], weave(r, blocks), None
    if kind == "ridges_3d":
        at = dict(zip(names[:3], r.sample(range(1, 40), 3)))
        blocks = [
            [
                [
                    n,
                    p,
                    round(0.1 * i, 2),
                    value(0, 9),
                    value(0, 9),
                    round(0.1 * r.randint(1, 9), 2) if i == 4 else "",
                ]
                for i in range(15)
            ]
            for n, p in at.items()
        ]
        return (
            ["Visit", "Time (day)", "Score", "Solid density", "Dashed density", "Focal X"],
            weave(r, blocks),
            None,
        )
    if kind == "tauc":
        rows = []
        n = r.randint(8, 12)
        for i in range(16):
            e = round(2.4 + 0.1 * i, 2)
            rows.append(
                [
                    300 + 20 * i,
                    value(),
                    e if i < n else "",
                    value() if i < n else "",
                    value() if 3 <= i < 7 else "",
                    3.05 if i == 0 else "",
                ]
            )
        return (
            [
                "Wavelength (nm)",
                "Absorbance (a.u.)",
                "Photon energy (eV)",
                "Tauc value",
                "Tauc fit",
                "Band gap (eV)",
            ],
            rows,
            None,
        )
    if kind == "volcano":
        rows = []
        for i in range(60):
            fc, p = round(r.uniform(-4, 4), 3), float(f"{10 ** r.uniform(-9, -0.01):.4g}")
            told = "NS" if abs(fc) < 1 else ("Up" if fc > 0 else "Down")
            rows.append(
                [f"G{i}", fc, p, round(-math.log10(p), 6) if seed % 2 else min(1, p * 1.5), told]
            )
        return (
            [
                "gene",
                "log2FoldChange",
                "pvalue",
                "-log10(padj)" if seed % 2 else "padj",
                "Significance",
            ],
            rows,
            None,
        )
    if kind == "survival":
        rows = []
        for k in range(3):
            for _ in range(r.randint(6, 15)):
                cells = ["", "", ""]
                cells[k] = 1 if r.random() < 0.6 else 0
                rows.append([r.randint(1, 12), *cells])  # 时刻故意撞在一起
        r.shuffle(rows)
        return ["Days", *names[:3]], rows, R.event_recipe("t.csv", None, "Days", tuple(names[:3]))
    if kind == "bins":
        edges = sorted(r.sample(range(0, 60), 6))
        rows = [
            [
                round((a + b) / 2 + 0.1 * (b - a), 4),
                a,
                b,
                value(20, 40),
                value(1, 3),
                -value(1, 3),
                value(3, 6),
                -value(3, 6),
            ]
            for a, b in zip(edges, edges[1:])
        ]
        return (
            [
                "Momentum [GeV]",
                "Momentum [GeV] LOW",
                "Momentum [GeV] HIGH",
                "Rate",
                "stat +",
                "stat -",
                "sys +",
                "sys -",
            ],
            rows,
            None,
        )
    if kind in ("unit_bars", "unit_trend"):
        first = ["wt", "ko", "resc"] if kind == "unit_bars" else sorted(r.sample(range(30), 4))
        rows = [
            [c, f"m{i}", "" if r.random() < 0.05 else value()]
            for c in first
            for i in range(r.randint(3, 6))
            for _ in range(r.randint(1, 9))  # 每个个体测的次数差很多
        ]
        r.shuffle(rows)
        if kind == "unit_bars":
            layers = [("bar", how), ("errorbar", how, "overlay"), ("points", "none", "overlay")]
            return (
                ["arm", "mouse", "v"],
                rows,
                mk("t.csv", "comparison", layers, ["v"], x="arm", unit="mouse"),
            )
        layers = [("line", how), ("band", how, "overlay"), ("points", "none", "overlay")]
        return ["t", "mouse", "v"], rows, mk("t.csv", "trend", layers, ["v"], x="t", unit="mouse")
    if kind == "facet_bars":  # 先画的一格矮、后画的一格高十倍；有的误差线伸到 0 以下
        rows = [
            [s, c, repr(abs(r.gauss(3, 3)) * k + 0.01)]
            for s, k in (("east", 1), ("west", 10))
            for c in ("wt", "ko", "resc")
            for _ in range(r.randint(3, 6))
        ]
        layers = [("bar", how), ("errorbar", how, "overlay")]
        return (
            ["site", "arm", "v"],
            rows,
            mk("t.csv", "comparison", layers, ["v"], x="arm", facet="site"),
        )
    if kind == "facet_dots":
        rows = [
            [s, c, g, value()]
            for s in ("east", "west")
            for c in ("wt", "ko", "resc")
            for g in ("ctrl", "drug")
            if (s, c, g) != ("west", "ko", "drug")
            for _ in range(r.randint(3, 6))
        ]
        r.shuffle(rows)
        layers = [
            ("hline_summary", how),
            ("errorbar", how, "overlay"),
            ("jitter", "none", "overlay"),
        ]
        return (
            ["site", "arm", "dose", "v"],
            rows,
            mk("t.csv", "comparison", layers, ["v"], x="arm", group="dose", facet="site"),
        )
    if kind == "facet_lines":
        rows = [
            [s, g, t, "" if r.random() < 0.15 else value()]
            for s in ("east", "west", "north")
            for g in ("ctrl", "drug")
            for t in sorted(r.sample(range(30), 7))
        ]
        r.shuffle(rows)
        return (
            ["site", "arm", "t", "v"],
            rows,
            mk("t.csv", "trend", [("line", "none")], ["v"], x="t", group="arm", facet="site"),
        )
    if kind == "facet_scatter":
        rows = [
            [s, g, value(), value()]
            for s in ("east", "west")
            for g in ("ctrl", "drug")
            for _ in range(r.randint(5, 9))
        ]
        r.shuffle(rows)
        layers = ["points", ("fit_line", "none", "overlay")]
        return (
            ["site", "arm", "dose", "v"],
            rows,
            mk("t.csv", "relationship", layers, ["v"], x="dose", group="arm", facet="site"),
        )
    if kind == "large_line":
        blocks = []
        for g in ("ctrl", "drug"):
            holes = {i for a in r.sample(range(50, 1400), 4) for i in range(a, a + r.randint(1, 4))}
            peak = r.randrange(1500)
            blocks.append(
                [
                    [
                        round(0.5 * i, 2),
                        g,
                        "" if i in holes else value() + (900 * unit if i == peak else 0),
                    ]
                    for i in range(1500)
                ]
            )
        return (
            ["t", "arm", "v"],
            weave(r, blocks),
            mk("t.csv", "trend", [("line", "none")], ["v"], x="t", group="arm"),
        )
    rows = [
        [value(), g, "" if r.random() < 0.02 else value()]
        for g in ("ctrl", "drug")
        for _ in range(1500)
    ]
    r.shuffle(rows)
    return (
        ["dose", "arm", "v"],
        rows,
        mk("t.csv", "relationship", ["points"], ["v"], x="dose", group="arm"),
    )


def recipe_for(kind, seed, folder, s):
    if kind == "bins":
        found = R.default_candidates(adf.profile_folder(folder), values=s, confirmed=R.Confirmed())
        return found.items[seed % 2].recipe
    (cols,) = [c for k, c in R._special_readings(s) if k == kind]
    return R._special_recipe(adf.TableEntry("t.csv", s.sheet, False, s), kind, cols)


@pytest.fixture(scope="module")
def drawn(tmp_path_factory):
    if WORKER_PY is None:
        return {}
    base = tmp_path_factory.mktemp("more")
    cases = []
    for kind in KINDS:
        for seed in SEEDS:
            header, rows, rec = table(kind, seed)
            work = base / f"{kind}-{seed}"
            work.mkdir()
            with (work / "t.csv").open("w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerows([header, *rows])
            with pytest.MonkeyPatch.context() as m:
                if kind.startswith("large"):  # 把大表的界线与点数上限压低：几千行也走缩减
                    m.setattr(adf, "SMALL_ROWS", 100)
                    m.setattr(T, "LARGE_BINS_MAX", BINS)
                    m.setattr(T, "LARGE_POINTS_MAX", POINTS)
                s = adf.inspect_data_source(work / "t.csv", None, v2=True, allow_large=True)
                assert (s.large is not None) == kind.startswith("large")
                rec = rec or recipe_for(kind, seed, work, s)
                entry = adf.TableEntry("t.csv", s.sheet, False, s)
                script = T.render_recipe_script(entry, rec, data_rel="t.csv", stem="fig")
            write_rendered(work, script, "fig")
            cases.append({"id": work.name, "dir": str(work)})
    proc = subprocess.run(
        [WORKER_PY, "-c", PROBE],
        input=json.dumps(cases),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"},
        timeout=300,
    )
    assert proc.returncode == 0, proc.stderr[-3000:]
    line = next(ln for ln in proc.stdout.splitlines() if ln.startswith("JSON:"))
    return {k: (raw(base / k / "t.csv"), v) for k, v in json.loads(line[5:]).items()}


BINS, POINTS = 40, 200
each = pytest.mark.parametrize("seed", SEEDS)


@needs_worker
@pytest.mark.parametrize("kind", [k for k in KINDS if not k.endswith("_3d")])
def test_nothing_drawn_falls_outside_the_axes(drawn, kind):
    for seed in SEEDS:
        _, d = drawn[f"{kind}-{seed}"]
        for ax in d["axes"]:
            pts = [
                p for i in [*ax["lines"], *ax["points"]] if i["label"][:1] != "_" for p in i["xy"]
            ]
            pts += [
                p for k in ("polys", "segs", "errors") for i in ax[k] for s in i["xy"] for p in s
            ]
            pts += [
                (x, y) for i in ax["bars"] for x0, x1, *ys in i["xy"] for x in (x0, x1) for y in ys
            ]
            assert not outside((ax["xlim"], ax["ylim"]), pts), (kind, seed)
            assert ax["scale"] == ["linear", "linear"], (kind, seed)


def rows_by(rows, *keys):
    out = {}
    for row in rows:
        out.setdefault(tuple(row[k] for k in keys), []).append(row)
    return out


def same(a, b, rel=1e-9):
    """两串点逐个、按先后相同。"""
    return len(a) == len(b) and all(
        len(p) == len(q)
        and all(math.isclose(x, y, rel_tol=rel, abs_tol=1e-9 * (1 + abs(y))) for x, y in zip(p, q))
        for p, q in zip(a, b)
    )


def bag(points):
    return sorted(tuple(round(v, 9) for v in p) for p in points)


def named(items, name):
    """标签里写着这个名字的那一个图元。"""
    (found,) = [i for i in items if name in i["label"].split(" | ")]
    return found


def shown(items):
    return [i for i in items if not i["label"].startswith("_")]


def tick_of(ticks, name):
    (at,) = [p for p, t in ticks if t.splitlines()[:1] == [name]]
    return at


def key(ax_or_fig, text):
    (found,) = [e for e in ax_or_fig["legend"] if e[0] == text]
    return found


def one_axes(d):
    assert len(d["axes"]) == 1
    return d["axes"][0]


# --------------------------------------------------------------------------- 特殊图
@needs_worker
@each
def test_bubble_areas_are_in_proportion_to_the_size_column(drawn, seed):
    rows, d = drawn[f"bubble-{seed}"]
    ax = one_axes(d)
    assert ax["xlabel"] == "Exposure" and ax["ylabel"] == "Response"
    seen, ratio = {}, set()
    arms = rows_by(rows, "Arm")
    for (arm,), mine in arms.items():
        art = named(ax["points"], arm)
        assert same(art["xy"], [(float(q["Exposure"]), float(q["Response"])) for q in mine])
        assert len(art["s"]) == len(mine)
        ratio |= {round(s / float(q["Sample size"]), 6) for s, q in zip(art["s"], mine)}
        assert key(ax, arm)[1] == art["colors"]
        seen[arm] = art["colors"][0]
    assert len(set(seen.values())) == len(arms) and len(ratio) == 1
    sizes = {float(q["Sample size"]) for q in rows}
    told = [(float(t), s[0]) for t, _c, s in ax["legend"] if t not in seen]
    assert {v for v, _ in told} <= sizes and {min(sizes), max(sizes)} <= {v for v, _ in told}
    assert {round(s / v, 6) for v, s in told} == ratio  # 图例的圆与图上的圆同一把尺子


@needs_worker
@each
def test_every_trial_has_its_own_row_even_without_events(drawn, seed):
    rows, d = drawn[f"event_raster-{seed}"]
    ax = one_axes(d)
    assert ax["ylim"][0] > ax["ylim"][1]  # 第一次试验在最上面
    taken = set()
    for (cond,), mine in rows_by(rows, "Condition").items():
        ((middle, text),) = [(p, t) for p, t in ax["yticks"] if t.splitlines()[:1] == [cond]]
        trials = rows_by(mine, "Trial")
        assert text.splitlines()[1] == f"(n = {len(trials)})"  # 没有事件的试次也算一次
        first = middle - (len(trials) - 1) / 2
        drew = {}
        for (x0, y0), (x1, y1) in named(ax["segs"], cond)["xy"]:
            assert x0 == x1
            drew.setdefault(round((y0 + y1) / 2 - first, 6), []).append(x0)
        for k, quads in enumerate(trials.values()):  # 按第一次出现的先后往下排
            times = [float(q["Time (s)"]) for q in quads if q["Time (s)"]]
            assert near(drew.pop(k, []), times), (cond, k)
            assert first + k not in taken
            taken.add(first + k)
        assert not drew
    assert taken == set(range(len(taken)))


def check_swarm(ax, rows, order, ticks):
    for name in order:
        mine = [q for q in rows if q["Feature"] == name]
        art, at = named(ax["points"], name), tick_of(ticks, name)
        assert all(abs(y - at) <= 0.4 + 1e-9 for _x, y in art["xy"])
        lo, hi = (f(float(q["Feature value"]) for q in mine) for f in (min, max))
        want = [
            (float(q["SHAP value"]), (float(q["Feature value"]) - lo) / (hi - lo)) for q in mine
        ]
        assert art["clim"] == [0, 1]
        assert bag(zip([x for x, _ in art["xy"]], art["c"])) == bag(
            want
        )  # 每个点的颜色是它自己那一行的
        assert len(bag(art["xy"])) == len(set(bag(art["xy"]))) or len(set(bag(want))) < len(want)
    assert ax["ylim"][0] > ax["ylim"][1]


@needs_worker
@each
def test_swarm_points_keep_their_own_value_and_colour(drawn, seed):
    rows, d = drawn[f"beeswarm-{seed}"]
    ax, bar = d["axes"]
    order = [k for (k,) in rows_by(rows, "Feature")]
    check_swarm(ax, rows, order, ax["yticks"])
    assert [t for _p, t in ax["yticks"]] == order and ax["xlabel"] == "SHAP value"
    assert [t for _p, t in bar["yticks"]] == ["Low", "High"] and bar["ylabel"] == "Feature value"


@needs_worker
@each
def test_the_shap_dashboard_ranks_by_mean_absolute_value(drawn, seed):
    rows, d = drawn[f"shap_dashboard-{seed}"]
    left, right, ring, _bar = (
        d["axes"] if d["axes"][2]["polys"] else [*d["axes"][:2], *d["axes"][:1:-1]]
    )
    mean = {
        k: statistics.fmean(abs(float(q["SHAP value"])) for q in mine)
        for (k,), mine in rows_by(rows, "Feature").items()
    }
    ranked = sorted(mean, key=mean.get, reverse=True)
    assert [t for _p, t in left["yticks"]] == ranked and left["ylim"][0] > left["ylim"][1]
    for name in ranked:
        (box,) = named(left["polys"], name)["xy"]
        xs, ys = [x for x, _ in box], [y for _, y in box]
        assert min(xs) == 0 and close(max(xs), mean[name])
        assert min(ys) < tick_of(left["yticks"], name) < max(ys)
    assert left["ylim"] == right["ylim"]  # 右格不写名字，与左格一行对一行
    check_swarm(right, rows, ranked, left["yticks"])
    group = {q["Feature"]: q["Feature group"] for q in rows}
    for g in set(group.values()):
        share = sum(v for k, v in mean.items() if group[k] == g) / sum(mean.values())
        art = named(ring["polys"], g)
        assert math.isclose(area(art["xy"][0]) / (math.pi * (1 - 0.6**2)), share, rel_tol=2e-3)
        (text,) = [e for e in ring["legend"] if e[0].startswith(f"{g} ")]
        assert text[0] == f"{g} {100 * share:.1f}%" and text[1] == art["colors"]
        for name in (k for k in group if group[k] == g):  # 左格的条与环同色
            assert named(left["polys"], name)["colors"] == art["colors"]


def area(points):
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, [*points[1:], points[0]]))) / 2


def scale_bar(ax, unit, gap):
    """比例尺画多长就标多少；取 1 / 2 / 5 × 10ⁿ，长度是相邻两条线间距的三成到一整格，既看得清也不超过错开的距离。"""
    (bar,) = [i for i in ax["lines"] if i["label"] == "_scale"]
    tall = bar["xy"][1][1] - bar["xy"][0][1]
    (text,) = [t for t, *_ in ax["texts"] if t.strip().endswith(unit)]
    assert math.isclose(float(text.split()[0]), tall, rel_tol=1e-5)
    lead = tall / 10 ** math.floor(math.log10(tall) + 1e-9)
    assert any(math.isclose(lead, m, rel_tol=1e-6) for m in (1, 2, 5))
    assert 0.29 <= tall / gap <= 1 + 1e-9


@needs_worker
@pytest.mark.parametrize("kind", ["signal_stack", "ridgeline", "offset_lines"])
@each
def test_stacked_traces_are_only_shifted_never_rescaled(drawn, seed, kind):
    rows, d = drawn[f"{kind}-{seed}"]
    ax = one_axes(d)
    if kind == "offset_lines":
        x, *cols = rows[0]
        want = {c: [(float(q[x]), float(q[c])) for q in rows] for c in cols}
        short = {c: c.split()[0] for c in cols}
    else:
        x, who, y = rows[0]
        want = {
            k: [(float(q[x]), float(q[y])) for q in mine]
            for (k,), mine in rows_by(rows, who).items()
        }
        short = {k: k for k in want}
    lifts = []
    for name, pts in want.items():
        got = named(ax["lines"], name)["xy"]
        lift = got[0][1] - pts[0][1]
        top = max(abs(v) for _, v in got)
        assert len(got) == len(pts)
        for (a, b), (p, q) in zip(got, pts):
            assert a == p and abs(b - q - lift) <= 1e-9 * top
        mark = tick_of(ax["yticks"], short[name])
        lifts.append(mark if kind != "offset_lines" else min(b for _, b in got))
        if kind == "ridgeline":
            assert math.isclose(lift, mark, rel_tol=1e-9, abs_tol=1e-9 * top)  # 从自己的基线算起
        else:  # 名字对着自己那条线
            assert min(b for _, b in got) - 1e-9 * top <= mark <= max(b for _, b in got)
    gaps = [a - b for a, b in zip(lifts, lifts[1:])]
    assert min(gaps) > 0 and all(
        math.isclose(g, gaps[0], rel_tol=1e-6) for g in gaps
    )  # 第一条在最上面，等距
    if kind == "ridgeline":
        fills = [i for i in ax["polys"] if i["label"] == "_ridge"]
        for (name, pts), art in zip(want.items(), fills, strict=True):
            base = tick_of(ax["yticks"], name)
            ys = [y for _x, y in art["xy"][0]]
            assert close(min(ys), base) or min(ys) >= base
            assert math.isclose(max(ys) - base, max(v for _, v in pts), rel_tol=1e-9)
            assert art["colors"] == [named(ax["lines"], name)["color"]]
    else:
        scale_bar(ax, "uV" if kind == "signal_stack" else "a.u.", gaps[0])
    if kind == "offset_lines":
        assert ax["xlim"][0] > ax["xlim"][1]  # 红外波数从大到小


@needs_worker
@each
def test_radar_spokes_carry_their_own_metric_from_zero(drawn, seed):
    rows, d = drawn[f"radar-{seed}"]
    ax = one_axes(d)
    metric, *series = rows[0]
    assert ax["ylim"][0] == 0
    for name in series:
        art = named(ax["lines"], name)
        *pts, last = art["xy"]
        assert last[1] == pts[0][1] and close(last[0] - pts[0][0], 2 * math.pi)  # 闭合
        for q, (angle, v) in zip(rows, pts, strict=True):
            assert close(tick_of(ax["xticks"], q[metric]), angle) and v == float(q[name])
        assert key(ax, name)[1] == [art["color"]]
    angles = sorted(p for p, _ in ax["xticks"])
    assert all(close(b - a, 2 * math.pi / len(rows)) for a, b in zip(angles, angles[1:]))


def spans_apart(spans):
    spans = sorted(spans)
    return all(a[1] <= b[0] + 1e-9 * abs(b[1]) for a, b in zip(spans, spans[1:]))


@needs_worker
@each
def test_sankey_widths_match_the_table_and_join_their_own_nodes(drawn, seed):
    rows, d = drawn[f"sankey-{seed}"]
    ax = one_axes(d)
    links = {(q["Source"], q["Target"]): float(q["Value"]) for q in rows}
    boxes, colors = {}, {}
    for name in {n for pair in links for n in pair}:
        art = named(ax["polys"], name)
        xs, ys = zip(*art["xy"][0])
        boxes[name], colors[name] = (min(xs), max(xs), min(ys), max(ys)), art["colors"]
        ((x, y),) = [(x, y) for t, x, y in ax["texts"] if t == name]
        assert close(y, (min(ys) + max(ys)) / 2) and not min(xs) <= x <= max(xs)
        assert min(abs(x - min(xs)), abs(x - max(xs))) < 0.1
        out = sum(v for (a, _b), v in links.items() if a == name)
        into = sum(v for (_a, b), v in links.items() if b == name)
        assert math.isclose(max(ys) - min(ys), max(out, into), rel_tol=1e-9)
    columns = {}
    for box in boxes.values():
        columns.setdefault(round(box[0], 6), []).append(box[2:])
    assert all(spans_apart(c) for c in columns.values())
    starts, ends = {}, {}
    for (a, b), v in links.items():
        art = named(ax["polys"], f"{a} → {b}")
        pts = art["xy"][0]
        left, right = min(x for x, _ in pts), max(x for x, _ in pts)
        assert close(left, boxes[a][1]) and close(right, boxes[b][0]) and left < right
        for at, who, ends_of in ((left, a, starts), (right, b, ends)):
            ys = [y for x, y in pts if x == at]
            assert math.isclose(max(ys) - min(ys), v, rel_tol=1e-9)
            slack = 1e-9 * boxes[who][3]
            assert boxes[who][2] - slack <= min(ys) and max(ys) <= boxes[who][3] + slack
            ends_of.setdefault(who, []).append((min(ys), max(ys)))
        assert art["colors"] == colors[a]
    assert all(spans_apart(v) for v in [*starts.values(), *ends.values()])


@needs_worker
@each
def test_network_edges_join_the_named_nodes_in_the_right_panel(drawn, seed):
    rows, d = drawn[f"network-{seed}"]
    top = max(abs(float(q["Weight"])) for q in rows)
    where, both, tones = None, 0, {}
    for ax, ((period,), mine) in zip(d["axes"], rows_by(rows, "Period").items(), strict=True):
        assert ax["title"] == period
        spots = [i["xy"][0] for i in ax["lines"] if i["label"] == "_node"]
        at = {t: min(spots, key=lambda p: math.dist(p, (x, y))) for t, x, y in ax["texts"]}
        assert set(at) == {n for q in rows for n in (q["Source"], q["Target"])}
        assert len({tuple(p) for p in at.values()}) == len(at) and where in (None, at)
        where = at  # 两格里同一个结点在同一处
        edges = shown(ax["lines"])
        assert len(edges) == len(mine) == len(ax["arrows"])
        for q in mine:
            a, b, w = q["Source"], q["Target"], float(q["Weight"])
            w = -w if q.get("Sign") == "negative" else w
            art = named(edges, f"{a} → {b}")
            nearest = [
                min(at, key=lambda n: math.dist(at[n], p)) for p in (art["xy"][0], art["xy"][-1])
            ]
            assert nearest == [a, b]
            assert math.isclose(art["lw"], 0.5 + 2.5 * abs(w) / top, rel_tol=1e-9)
            tones.setdefault(w < 0, set()).add(art["color"])
            heads = [i for i in ax["arrows"] if i["xy"] == art["xy"][-1]]
            assert [h["color"] for h in heads] == [art["color"]]  # 箭头在终点那一头
        pairs = {(q["Source"], q["Target"]) for q in mine}
        for a, b in pairs & {(b, a) for a, b in pairs}:  # 一来一回的两条不走同一条弧
            there, back = (named(edges, f"{p} → {q}")["xy"] for p, q in ((a, b), (b, a)))
            assert math.dist(there[len(there) // 2], back[len(back) // 2]) > 0.05
            both += 1
    assert both
    assert all(len(v) == 1 for v in tones.values()) and tones[True] != tones[False]
    assert key(d, "Weight +")[1] == [*tones[False]] and key(d, "Weight \u2212")[1] == [*tones[True]]


@needs_worker
@each
def test_pie_slices_start_at_the_top_and_carry_their_own_share(drawn, seed):
    rows, d = drawn[f"pie-{seed}"]
    ax = one_axes(d)
    assert ax["xlim"][0] < ax["xlim"][1]
    done = 0.0
    for q in rows:
        share = float(q["Share"]) / 100
        art = named(ax["polys"], q["Part"])
        pts = art["xy"][0]
        assert math.isclose(area(pts), math.pi * share, rel_tol=5e-3)
        middle = 2 * math.pi * (done + share / 2)  # 顺时针
        ((x, y),) = [(x, y) for t, x, y in ax["texts"] if t == f"{q['Part']}\n{100 * share:.3g}%"]
        assert math.isclose(math.atan2(x, y) % (2 * math.pi), middle, rel_tol=1e-6)
        inside = (0.5 * math.sin(middle), 0.5 * math.cos(middle))
        assert encloses(pts, inside)
        done += share
    assert len({i["colors"][0] for i in ax["polys"]}) == len(rows)


def encloses(poly, point):
    x, y = point
    hit = False
    for (x0, y0), (x1, y1) in zip(poly, [*poly[1:], poly[0]]):
        if (y0 > y) != (y1 > y) and x < x0 + (x1 - x0) * (y - y0) / (y1 - y0):
            hit = not hit
    return hit


@needs_worker
@each
def test_curves_in_space_keep_their_own_position(drawn, seed):
    rows, d = drawn[f"curves_3d-{seed}"]
    ax = one_axes(d)
    x, at, z, who = rows[0]
    assert (ax["xlabel"], ax["ylabel"], ax["zlabel"]) == (x, at, z)
    for (name,), mine in rows_by(rows, who).items():
        art = named(ax["lines"], name)
        assert same(art["xy"], [(float(q[x]), float(q[at]), float(q[z])) for q in mine])
        assert key(ax, name)[1] == [art["color"]]
    assert {p for p, _ in ax["yticks"]} == {float(q[at]) for q in rows}


@needs_worker
@each
def test_ridges_in_space_tell_the_two_densities_and_the_focal_points_apart(drawn, seed):
    rows, d = drawn[f"ridges_3d-{seed}"]
    ax = one_axes(d)
    styles = {"Solid density": "-", "Dashed density": "--"}
    assert ax["xlabel"] == "Score" and ax["ylabel"] == "Time (day)"
    for (name,), mine in rows_by(rows, "Visit").items():
        for col, style in styles.items():
            (art,) = [i for i in ax["lines"] if {name, col} <= set(i["label"].split(" | "))]
            assert same(
                art["xy"], [tuple(float(q[c]) for c in ("Score", "Time (day)", col)) for q in mine]
            )
            assert art["ls"] == style and key(ax, name)[1] == [art["color"]]
        (dot,) = [i for i in ax["lines"] if {name, "Focal X"} <= set(i["label"].split(" | "))]
        assert same(
            dot["xy"],
            [(float(q["Focal X"]), float(q["Time (day)"]), 0.0) for q in mine if q["Focal X"]],
        )
        assert dot["color"] == art["color"] and dot["marker"] == "o"


@needs_worker
@each
def test_tauc_panels_use_only_the_values_in_the_table(drawn, seed):
    rows, d = drawn[f"tauc-{seed}"]
    left, right = d["axes"]
    for ax, x, y in (
        (left, "Wavelength (nm)", "Absorbance (a.u.)"),
        (right, "Photon energy (eV)", "Tauc value"),
    ):
        assert ax["xlabel"] == x and ax["ylabel"] == y
        assert same(named(ax["lines"], y)["xy"], [(float(q[x]), float(q[y])) for q in rows if q[y]])
    fit = named(right["lines"], "Tauc fit")
    assert same(
        fit["xy"],
        [(float(q["Photon energy (eV)"]), float(q["Tauc fit"])) for q in rows if q["Tauc fit"]],
    )
    assert [t for t, *_ in right["texts"] if "3.05" in t and t.endswith("eV")]


@needs_worker
@each
def test_volcano_points_use_the_adjusted_p_and_the_class_in_the_table(drawn, seed):
    rows, d = drawn[f"volcano-{seed}"]
    ax = one_axes(d)
    logged = "-log10(padj)" in rows[0]
    assert "log2FoldChange" in ax["xlabel"] and "padj" in ax["ylabel"] and "log" in ax["ylabel"]
    tones = {}
    for (told,), mine in rows_by(rows, "Significance").items():
        art = named(ax["points"], told)
        want = [
            (
                float(q["log2FoldChange"]),
                float(q["-log10(padj)"]) if logged else -math.log10(float(q["padj"])),
            )
            for q in mine
        ]
        assert bag(art["xy"]) == bag(want)
        assert key(ax, told)[1] == art["colors"]
        (tones[told],) = art["colors"]
        assert min(ax["ylim"]) < min(y for _, y in want) and max(y for _, y in want) < max(
            ax["ylim"]
        )
    assert len(set(tones.values())) == 3
    r, g, b = (int(tones["NS"][i : i + 2], 16) for i in (1, 3, 5))
    assert r == g == b  # 不显著的是灰色


# --------------------------------------------------------------------------- 生存曲线、分箱误差
@needs_worker
@each
def test_survival_steps_are_the_product_limit_of_each_group(drawn, seed):
    rows, d = drawn[f"survival-{seed}"]
    ax = one_axes(d)
    days, *groups = rows[0]
    assert ax["ylim"][0] == 0
    for g in groups:
        people = [(int(q[days]), q[g] == "1") for q in rows if q[g]]
        art = [i for i in ax["lines"] if g in i["label"].split(" | ")]
        (curve,) = [i for i in art if i["draw"] == "steps-post"]
        assert curve["xy"][0] == [0, 1] and curve["xy"][-1][0] == max(t for t, _ in people)

        def alive(t):
            """到时刻 t（含）为止还没发生事件的概率：用分数算，不带舍入。"""
            p = Fraction(1)
            for u in {u for u, hit in people if hit and u <= t}:
                p *= 1 - Fraction(
                    sum(1 for w, hit in people if hit and w == u),
                    sum(1 for w, _ in people if w >= u),
                )
            return float(p)

        assert {t for t, _ in curve["xy"]} >= {t for t, hit in people if hit}
        assert all(math.isclose(y, alive(t), abs_tol=1e-12) for t, y in curve["xy"])
        ticks = [p for i in art if i is not curve for p in i["xy"]]
        gone = sorted({t for t, hit in people if not hit})
        assert same(ticks, [(t, alive(t)) for t in gone])
        assert key(ax, f"{g} (n={len(people)})")[1] == [curve["color"]]


@needs_worker
@each
def test_binned_errors_reach_the_bin_edges_and_their_own_source(drawn, seed):
    rows, d = drawn[f"bins-{seed}"]
    ax = one_axes(d)
    source = ("stat", "sys")[seed % 2]
    assert ax["title"] == source
    x = "Momentum [GeV]"
    (dots,) = [
        i["xy"] for i in [*ax["points"], *ax["lines"]] if i["xy"] and not i["label"].startswith("_")
    ]
    assert same(dots, [(float(q[x]), float(q["Rate"])) for q in rows])
    want = []
    for q in rows:
        y = float(q["Rate"])
        want.append((float(q[x + " LOW"]), y, float(q[x + " HIGH"]), y))
        want.append(
            (float(q[x]), y + float(q[source + " -"]), float(q[x]), y + float(q[source + " +"]))
        )
    (bars,) = ax["errors"]
    assert bag([(*a, *b) for a, b in bars["xy"]]) == bag(want)


# --------------------------------------------------------------------------- 按个体等权
def per_mouse(rows, first):
    """每个（位置, 个体）先取均值，再把个体放在一起。"""
    out = {}
    for (at, _m), mine in rows_by([q for q in rows if q["v"]], first, "mouse").items():
        out.setdefault(at, []).append(statistics.fmean(float(q["v"]) for q in mine))
    return out


@needs_worker
@each
def test_bars_and_errors_count_every_subject_once(drawn, seed):
    rows, d = drawn[f"unit_bars-{seed}"]
    ax = one_axes(d)
    want = per_mouse(rows, "arm")
    ((_l, bars),) = [(b["label"], b["xy"]) for b in ax["bars"]]
    assert len(bars) == len(want)
    for at, text in ax["xticks"]:
        arm = text.splitlines()[0]
        mid, low, high = spread_of(
            want[arm], ("mean_sd", "mean_sem", "mean_ci95", "median_iqr")[seed % 4]
        )
        (bar,) = [b for b in bars if b[0] < at < b[1]]
        assert bar[2] == 0 and close(bar[3], mid)
        (err,) = [e for e in ax["errors"][0]["xy"] if bar[0] < e[0][0] < bar[1]]
        assert near(
            [y for _, y in err], [low, high], rel=(high - low) / abs(low) * T_ROUNDING + 1e-9
        )
        dots = [y for i in ax["points"] for x, y in i["xy"] if abs(x - at) < 0.5]
        assert near(
            dots, [float(q["v"]) for q in rows if q["arm"] == arm and q["v"]]
        )  # 读数一个不少
        if "n = " in text:
            assert int(re.search(r"n = (\d+)", text)[1]) == len(want[arm])


@needs_worker
@each
def test_a_trend_summary_counts_every_subject_once(drawn, seed):
    rows, d = drawn[f"unit_trend-{seed}"]
    ax = one_axes(d)
    want = {float(t): v for t, v in per_mouse(rows, "t").items()}
    how = ("mean_sd", "mean_sem", "mean_ci95", "median_iqr")[seed % 4]
    (line,) = [i["xy"] for i in shown(ax["lines"])]
    assert near([x for x, _ in line], list(want))
    (band,) = [i["xy"] for i in ax["polys"]]
    corners = [p for path in band for p in path]
    for x, y in line:
        mid, low, high = spread_of(want[x], how)
        assert close(y, mid)
        edge = [b for a, b in corners if a == x]
        slack = (high - low) * T_ROUNDING + 1e-9 * abs(high)
        assert abs(min(edge) - low) <= slack and abs(max(edge) - high) <= slack


# --------------------------------------------------------------------------- 分面
@needs_worker
@each
def test_faceted_bars_keep_their_tops_and_start_at_zero(drawn, seed):
    rows, d = drawn[f"facet_bars-{seed}"]
    cells = rows_by(rows, "site", "arm")
    how = ("mean_sd", "mean_sem", "mean_ci95", "median_iqr")[seed % 4]
    lowest = 0.0
    for ax in d["axes"]:
        (bars,), (errors,) = ax["bars"], ax["errors"]
        for at, text in ax["xticks"]:
            mine = [float(q["v"]) for q in cells[ax["title"], text.splitlines()[0]]]
            mid, low, high = spread_of(mine, how)
            ((_x0, _x1, floor, top),) = [b for b in bars["xy"] if b[0] < at < b[1]]
            ((_a, y0), (_b, y1)) = next(e for e in errors["xy"] if abs(e[0][0] - at) < 0.5)
            assert floor == 0 and close(top, mid)
            assert near([y0, y1], [low, high], rel=(high - low) / abs(low) * T_ROUNDING + 1e-9)
            assert ax["ylim"][1] >= max(high, mid)
            lowest = min(lowest, low)
    for ax in d["axes"]:  # 误差线没伸到 0 以下就从 0 起；伸下去了就露出来
        assert ax["ylim"][0] == 0 if lowest == 0 else 1.2 * lowest <= ax["ylim"][0] <= lowest


@needs_worker
@each
def test_faceted_dots_and_means_stay_in_their_own_panel(drawn, seed):
    rows, d = drawn[f"facet_dots-{seed}"]
    cells = rows_by(rows, "site", "arm", "dose")
    assert {a["title"] for a in d["axes"]} == {"east", "west"}
    how = ("mean_sd", "mean_sem", "mean_ci95", "median_iqr")[seed % 4]
    names = {tuple(t.splitlines()[0] for _p, t in a["xticks"]) for a in d["axes"]}
    assert len(names) == 1  # 两格的类别同一个先后
    legend = {e[0]: e[1] for a in d["axes"] for e in a["legend"]}
    for ax in d["axes"]:
        for dose in ("ctrl", "drug"):
            dots, means = named(ax["points"], dose), runs(named(ax["lines"], dose)["xy"])
            assert dots["colors"] == legend[dose]
            left = len(dots["xy"])
            for at, text in ax["xticks"]:
                mine = [
                    float(q["v"]) for q in cells.get((ax["title"], text.splitlines()[0], dose), [])
                ]
                got = [y for x, y in dots["xy"] if abs(x - at) < 0.5]
                left -= len(got)
                assert near(got, mine)
                here = [m for m in means if abs(m[0][0] - at) < 0.5]
                ends = [e for e in named(ax["errors"], dose)["xy"] if abs(e[0][0] - at) < 0.5]
                assert len(here) == len(ends) == bool(mine)
                if mine:
                    mid, low, high = spread_of(mine, how)
                    assert close(here[0][0][1], mid)
                    assert near(
                        [y for _, y in ends[0]],
                        [low, high],
                        rel=(high - low) / abs(low) * T_ROUNDING + 1e-9,
                    )
            assert left == 0


@needs_worker
@each
def test_faceted_lines_and_scatter_stay_in_their_own_panel(drawn, seed):
    rows, d = drawn[f"facet_lines-{seed}"]
    assert {a["title"] for a in d["axes"]} == {"east", "west", "north"}
    legend = {e[0]: e[1] for a in d["axes"] for e in a["legend"]}
    for ax in d["axes"]:
        for arm in ("ctrl", "drug"):
            mine = [q for q in rows if (q["site"], q["arm"]) == (ax["title"], arm)]
            want = sorted((float(q["t"]), float(q["v"]) if q["v"] else None) for q in mine)
            art = named(ax["lines"], arm)
            got = runs(art["xy"])
            assert len(got) == len(runs(want)) and all(same(a, b) for a, b in zip(got, runs(want)))
            assert [art["color"]] == legend[arm]
    rows, d = drawn[f"facet_scatter-{seed}"]
    assert {a["title"] for a in d["axes"]} == {"east", "west"}
    for ax in d["axes"]:
        for arm in ("ctrl", "drug"):
            pts = [
                (float(q["dose"]), float(q["v"]))
                for q in rows
                if (q["site"], q["arm"]) == (ax["title"], arm)
            ]
            assert bag(named(ax["points"], arm)["xy"]) == bag(pts)
            slope, cut = statistics.linear_regression(*zip(*pts))
            fit = named(ax["lines"], arm)["xy"]
            assert near([x for x, _ in fit], [min(pts)[0], max(pts)[0]])
            scale = max(abs(y) for _, y in pts)
            assert all(abs(y - cut - slope * x) <= 1e-8 * scale for x, y in fit)


# --------------------------------------------------------------------------- 大表缩减
@needs_worker
@each
def test_a_reduced_line_keeps_the_envelope_the_ends_and_every_break(drawn, seed):
    rows, d = drawn[f"large_line-{seed}"]
    ax = one_axes(d)
    for arm in ("ctrl", "drug"):
        full = [(float(q["t"]), float(q["v"]) if q["v"] else None) for q in rows if q["arm"] == arm]
        art = named(ax["lines"], arm)
        assert key(ax, arm)[1] == [art["color"]]
        there = {(round(x, 9), None if y is None else round(y, 9)) for x, y in full}
        kept = [(x, y) for x, y in art["xy"] if y is not None]
        assert {(round(x, 9), round(y, 9)) for x, y in kept} <= there  # 只挑，不造点
        assert len(kept) < len(full) / 4  # 真的缩减过
        solid = [p for p in full if p[1] is not None]
        assert kept[0] == solid[0] and kept[-1] == solid[-1]
        wide = 2 * (full[-1][0] - full[0][0]) / (BINS / 2)
        for x, y in solid:  # 每个读数附近都有不低于它、不高于它的点：起伏没有被抹掉
            close_by = [b for a, b in kept if abs(a - x) <= wide]
            assert min(close_by) <= y <= max(close_by)
        blanks = [x for x, y in full if y is None]
        for piece in runs(art["xy"]):  # 一段连着的线里不许跨过没有读数的地方
            assert not [x for x in blanks if piece[0][0] < x < piece[-1][0]]
        assert len(runs(art["xy"])) <= len(runs(full))


@needs_worker
@each
def test_a_reduced_scatter_keeps_real_points_and_the_extremes(drawn, seed):
    rows, d = drawn[f"large_scatter-{seed}"]
    ax = one_axes(d)
    for arm in ("ctrl", "drug"):
        full = [(float(q["dose"]), float(q["v"])) for q in rows if q["arm"] == arm and q["v"]]
        got = bag(named(ax["points"], arm)["xy"])
        assert set(got) <= set(bag(full)) and len(set(got)) == len(got)
        assert POINTS / 2 <= len(got) <= POINTS + 4
        for k in (0, 1):
            assert {min(p[k] for p in got), max(p[k] for p in got)} == {
                round(f(p[k] for p in full), 9) for f in (min, max)
            }
