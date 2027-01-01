"""从原始 CSV 另算一遍，和真正画出来的图元比（ADR 0178 修订 2026-12-29）。

产品里的期望指纹与脚本调用同一批函数，函数错了两边一起错。这里的对照只用标准库读原始文件，**不调用产品的任何取数、汇总函数**；
另一侧是生成的脚本在真 matplotlib 里跑完之后的线、多边形、柱、色块与刻度文字。
表由固定种子随机生成：打乱行序、随机单位倍数、随机缺格（写空或整行没有）。
"""

from __future__ import annotations

import csv
import dataclasses
import json
import math
import os
import random
import statistics
import subprocess

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_template as T
from tests.test_ai_data_template import WORKER_PY, mk, needs_worker, write_rendered

SEEDS = range(8)
KINDS = "dots given spread step cdf density fit paired forest peaks units lines band bars grouped stacked beside hist heatmap field box violin".split()

#: 跑完一批脚本，把画出来的东西原样倒出来（只认图元，不认产品的标签以外的任何约定）
PROBE = r"""
import json, runpy, sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import to_hex, to_rgba_array

plt.Figure.savefig = lambda *a, **k: None
num = lambda a: [[None if v != v else float(v) for v in row] for row in np.ma.filled(np.ma.asarray(a, float), np.nan)]
out = {}
for case in json.load(sys.stdin):
    sys.path.insert(0, case["dir"])
    runpy.run_path(case["dir"] + "/fig.py")["main"]()
    sys.path.pop(0)
    ax = plt.gcf().axes[0]
    plt.gcf().canvas.draw()
    hexes = lambda c: sorted({to_hex(v) for v in to_rgba_array(c)})
    leg = ax.get_legend()
    d = {"xlim": ax.get_xlim(), "ylim": ax.get_ylim(), "scale": [ax.get_xscale(), ax.get_yscale()], "legend": [], "colours": [], "points": [], "errors": [], "steps": [l.get_drawstyle() for l in ax.lines], "lines": [[l.get_label(), num(l.get_xydata())] for l in ax.lines], "fills": [], "meshes": [], "bars": []}
    for c in ax.collections:
        if type(c).__name__ == "QuadMesh":
            d["meshes"].append([num(c.get_coordinates()[0]), num(c.get_coordinates()[:, 0]), num(np.ma.asarray(c.get_array()).reshape(c.get_coordinates().shape[0] - 1, -1))])
        elif type(c).__name__ == "PathCollection":
            d["points"].append([c.get_label(), num(c.get_offsets())])
        elif "Poly" in type(c).__name__:
            d["fills"].append([c.get_label(), [num(p.vertices) for p in c.get_paths()]])
    for k in ax.containers:
        if type(k).__name__ == "BarContainer":
            d["bars"].append([k.get_label(), [[b.get_x(), b.get_x() + b.get_width(), b.get_y(), b.get_y() + b.get_height()] for b in k]])
    d["colours"] += [[l.get_label(), hexes(l.get_color())] for l in ax.lines]
    d["colours"] += [[c.get_label(), hexes(c.get_facecolor())] for c in ax.collections if len(c.get_facecolor())]
    d["colours"] += [[k.get_label(), hexes([b.get_facecolor() for b in k])] for k in ax.containers if type(k).__name__ == "BarContainer"]
    if leg is not None:
        for t, h in zip(leg.get_texts(), leg.legend_handles):
            d["legend"].append([t.get_text(), hexes(h.get_color() if hasattr(h, "get_color") else h.get_facecolor())])
    for k in ax.containers:
        if type(k).__name__ == "ErrorbarContainer":
            d["errors"].append([k.get_label(), [num(s) for col in k.lines[2] for s in col.get_segments()]])
    for n in "xy":
        axis = getattr(ax, n + "axis")
        d[n + "ticks"] = [[float(p), t.get_text()] for p, t in zip(axis.get_ticklocs(), axis.get_ticklabels())]
    out[case["id"]] = d
    plt.close("all")
print("JSON:" + json.dumps(out, default=float))
"""


# --------------------------------------------------------------------------- 随机的表
def table(kind, seed):
    """`(列名, 行, 配方)`；行里的 `""` 是写了位置、没有读数。"""
    r = random.Random(f"{kind}-{seed}")
    unit = r.choice([1e-3, 1, 250])

    def value(lo=1.0, hi=9.0):
        return round(r.uniform(lo, hi) * unit, 9)

    how = ("mean_sd", "mean_sem", "mean_ci95", "median_iqr")[seed % 4]
    if kind == "dots":
        rows = [
            [c, g, value()]
            for c in ("wt", "ko", "resc")
            for g in ("ctrl", "drug")
            for _ in range(r.randint(3, 9))
        ]
        rows += [["ko", "ctrl", ""], ["resc", "drug", ""]]
        r.shuffle(rows)
        layers = [("hline_summary", how), ("errorbar", how, "overlay")]
        layers.append((("jitter", "points")[seed % 2], "none", "overlay"))
        return (
            ["arm", "dose", "v"],
            rows,
            mk("t.csv", "comparison", layers, ["v"], x="arm", group="dose"),
        )
    if kind == "given":
        rows = [
            [c, value(), "" if c == "ko" else round(r.uniform(0.1, 0.9) * unit, 9)]
            for c in ("wt", "ko", "resc", "oe")
        ]
        r.shuffle(rows)
        rec = mk(
            "t.csv", "comparison", [("points", "none")], ["v"], x="arm", err="sd", err_kind="sd"
        )
        return ["arm", "v", "sd"], rows, rec
    if kind == "spread":
        rows = [
            [t, g, "" if r.random() < 0.1 else value()]
            for t in sorted(r.sample(range(30), 5))
            for g in ("alpha", "beta")
            for _ in range(5)
        ]
        r.shuffle(rows)
        layers = [("line", how), ("errorbar", how, "overlay"), ("points", "none", "overlay")]
        return ["t", "arm", "v"], rows, mk("t.csv", "trend", layers, ["v"], x="t", group="arm")
    if kind in ("cdf", "density"):
        rows = [[g, value()] for g in ("ctrl", "low", "high") for _ in range(r.randint(8, 25))]
        rows += [["low", ""], ["ctrl", rows[0][1]]]  # 空读数；两个一样的读数
        r.shuffle(rows)
        rec = mk(
            "t.csv",
            "distribution",
            ["ecdf" if kind == "cdf" else "density"],
            ["v"],
            group="dose",
        )
        return ["dose", "v"], rows, rec
    if kind == "fit":
        rows = [[value(), g, value()] for g in ("ctrl", "drug") for _ in range(r.randint(6, 12))]
        rows += [["", "ctrl", value(90, 99)], [value(90, 99), "drug", ""]]  # 缺一个坐标的不能算
        r.shuffle(rows)
        scale = ("linear", "log_xy", "log_x", "log_y")[seed % 4]
        layers = ["points", ("fit_line", "none", "overlay")]
        rec = mk("t.csv", "relationship", layers, ["v"], x="dose", group="arm", scale=scale)
        return ["dose", "arm", "v"], rows, rec
    if kind == "paired":
        rows = [[f"m{i}", p, value()] for i in range(r.randint(5, 9)) for p in ("pre", "post")]
        rows[r.randrange(1, len(rows))][2] = ""
        rows += [["m90", "post", value()]]  # 只测过一次
        first = rows.pop(0)
        r.shuffle(rows)
        layers = [
            "paired_lines",
            ("points", "none", "overlay"),
            ("hline_summary", "mean_sd", "overlay"),
        ]
        rec = mk("t.csv", "paired", layers, ["v"], x="phase", unit="mouse", paired=True)
        return ["mouse", "phase", "v"], [first, *rows], rec
    if kind == "forest":
        rows = [[f"gene{i}", *sorted(value() for _ in range(3))] for i in range(r.randint(3, 8))]
        rows = [[n, mid, lo, hi] for n, lo, mid, hi in rows]
        r.shuffle(rows)
        rec = mk("t.csv", "interval", ["errorbar", "points"], ["est", "lo", "hi"], x="gene")
        return ["gene", "est", "lo", "hi"], rows, rec
    if kind == "peaks":
        rows = []
        for i in range(41):
            bg = (50 + i) * unit
            peaks = [h * unit * math.exp(-(((i - c) / 4) ** 2)) for h, c in ((400, 14), (150, 27))]
            off = bg if seed % 2 else 0  # 峰列里含不含背景
            rows.append(
                [i, bg + sum(peaks) + value(), bg, bg + sum(peaks), *(v + off for v in peaks)]
            )
        ys = ["Raw", "Background", "Envelope", "C-C", "C-O"]
        layers = [("line", "none"), ("points", "none", "overlay")]
        rec = dataclasses.replace(
            mk("t.csv", "trend", layers, ys, x="eV"),
            peak_fit="absolute" if seed % 2 else "relative",
        )
        return ["eV", *ys], rows, rec
    if kind == "units":
        cols = ["volt_mV", "mass_mg", "gap_nm", "load_kPa"]
        r.shuffle(cols)
        rows = [[t, *(value() for _ in cols)] for t in range(r.randint(5, 9))]
        return ["t", *cols], rows, mk("t.csv", "trend", [("line", "none")], cols, x="t")
    if kind in ("lines", "band", "step"):
        xs = sorted(r.sample(range(0, 40), r.randint(5, 9)))
        reps = 4 if kind == "band" else 1
        rows = []
        for g in ("alpha", "beta"):
            blank = set(r.sample(xs, r.randint(0, 2)))
            gone = set(r.sample(xs, r.randint(0, 1)))
            for x in xs:
                if x in gone:
                    continue
                for k in range(reps):
                    lost = x in blank or (kind == "band" and r.random() < 0.15)
                    rows.append([x, g, "" if lost else value()])
        r.shuffle(rows)
        layers = (
            [({"lines": "line"}.get(kind, kind), "none")]
            if kind != "band"
            else [("line", "mean_sd"), ("band", "mean_sd", "overlay")]
        )
        return ["t", "arm", "v"], rows, mk("t.csv", "trend", layers, ["v"], x="t", group="arm")
    if kind == "bars":
        rows = [[c, value()] for c in ("wt", "ko", "resc", "oe") for _ in range(r.randint(3, 6))]
        rows += [["ko", ""]]
        r.shuffle(rows)
        order = r.choice(["as_given", "value_asc", "value_desc"])
        rec = mk("t.csv", "comparison", [("bar", "mean_sd")], ["v"], x="arm", order=order)
        return ["arm", "v"], rows, rec
    if kind in ("grouped", "hist"):
        arms = ("ctrl", "low", "high")[: r.randint(2, 3)]
        n = (3, 6) if kind == "grouped" else (12, 40)
        rows = [
            [c, g, value()]
            for c in ("wt", "ko", "resc")
            for g in arms
            if (c, g) != ("ko", "low")  # 这一格一行都没有
            for _ in range(r.randint(*n))
        ]
        rows += [["ko", "ctrl", ""]]
        r.shuffle(rows)
        if kind == "hist":
            rec = mk("t.csv", "distribution", ["hist"], ["v"], group="dose")
        else:
            rec = mk("t.csv", "comparison", [("bar", "mean_sd")], ["v"], x="arm", group="dose")
        return ["arm", "dose", "v"], rows, rec
    if kind in ("box", "violin"):
        rows = [[c, value(3, 6)] for c in ("wt", "ko", "resc") for _ in range(r.randint(8, 14))]
        rows += [[c, value(20, 30)] for c in r.sample(("wt", "ko", "resc"), 2)]  # 离群点
        rows += [["ko", ""]]
        r.shuffle(rows)
        return ["arm", "v"], rows, mk("t.csv", "comparison", [kind], ["v"], x="arm")
    if kind in ("stacked", "beside"):
        rows = [[f"site{i}", value(), value(), value()] for i in range(r.randint(3, 6))]
        r.shuffle(rows)
        mark = "stacked_bar" if kind == "stacked" else "bar"
        rec = mk("t.csv", "composition", [mark], ["sand", "silt", "clay"], x="site")
        return ["site", "sand", "silt", "clay"], rows, rec
    if kind == "heatmap":
        cols = [f"s{i}" for i in range(r.randint(3, 6))]
        rows = [
            [f"gene{i}", *("" if r.random() < 0.1 else value(-5, 5) for _ in cols)]
            for i in range(r.randint(4, 8))
        ]
        r.shuffle(rows)
        return ["gene", *cols], rows, mk("t.csv", "matrix", ["heatmap"], cols, x="gene")
    nx, ny = r.randint(5, 9), r.randint(4, 7)
    cut = set(r.sample(range(1, nx - 1), r.randint(1, 2)))
    keep = seed % 2 == 0
    rows = []
    for j in range(ny):
        for i in range(nx):
            lost = i in cut or r.random() < 0.05 * keep
            if keep or not lost:
                rows.append([i * 2.5, j * 1.5, "" if lost else value()])
    r.shuffle(rows)
    rec = mk("t.csv", "relationship", ["field_map"], ["y_nm"], x="x_nm", color="Ra_nm")
    return ["x_nm", "y_nm", "Ra_nm"], rows, rec


@pytest.fixture(scope="module")
def drawn(tmp_path_factory):
    if WORKER_PY is None:
        return {}
    base = tmp_path_factory.mktemp("facts")
    cases = []
    for kind in KINDS:
        for seed in SEEDS:
            header, rows, rec = table(kind, seed)
            work = base / f"{kind}-{seed}"
            work.mkdir()
            with (work / "t.csv").open("w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerows([header, *rows])
            s = adf.inspect_data_source(work / "t.csv", None)
            entry = adf.TableEntry("t.csv", s.sheet, False, s)
            write_rendered(
                work, T.render_recipe_script(entry, rec, data_rel="t.csv", stem="fig"), "fig"
            )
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
    return {k: (base / k / "t.csv", v) for k, v in json.loads(line[5:]).items()}


def outside(limits, points):
    """落在坐标轴范围外的点；贴边的算在里面。"""
    (x0, x1), (y0, y1) = (sorted(v) for v in limits)
    sx, sy = 1e-9 * (x1 - x0), 1e-9 * (y1 - y0)
    return [
        (x, y)
        for x, y in points
        if None not in (x, y) and not (x0 - sx <= x <= x1 + sx and y0 - sy <= y <= y1 + sy)
    ]


@needs_worker
@pytest.mark.parametrize("kind", KINDS)
def test_nothing_drawn_falls_outside_the_axes(drawn, kind):
    for seed in SEEDS:
        _, d = drawn[f"{kind}-{seed}"]
        pts = [p for part in ("lines", "points") for _, body in d[part] for p in body]
        pts += [p for part in ("errors", "fills") for _, body in d[part] for s in body for p in s]
        pts += [
            (x, y) for _, body in d["bars"] for x0, x1, *ys in body for x in (x0, x1) for y in ys
        ]
        for xs, ys, _values in d["meshes"]:
            ends = [(min(a), max(a)) for a in ([p[0] for p in xs], [p[1] for p in ys])]
            pts += list(zip(*ends))
        assert pts and not outside((d["xlim"], d["ylim"]), pts), (kind, seed)
        want = table(kind, seed)[2].scale if kind == "fit" else "linear"
        logs = [("linear", "log")[want in (f"log_{a}", "log_xy")] for a in "xy"]
        assert d["scale"] == logs, (kind, seed)


def raw(path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def close(a, b):
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)


def runs(points):
    """一条折线真正画出来的几段（空值处断开）。"""
    out, cur = [], []
    for x, y in [*points, (None, None)]:
        if x is None or y is None:
            out += [cur] if cur else []
            cur = []
        else:
            cur.append((x, y))
    return out


def readings(rows, arm):
    """`{x: 有读数的值}`；写了位置、一个读数都没有的 x 对应空列表。"""
    by_x = {}
    for row in rows:
        if row["arm"] == arm:
            by_x.setdefault(float(row["t"]), []).extend([float(row["v"])] if row["v"] else [])
    return dict(sorted(by_x.items()))


def of_arm(items, arm):
    found = [body for label, body in items if arm in label.split(" | ")]
    assert len(found) == 1, (arm, [label for label, _ in items])
    return found[0]


each = pytest.mark.parametrize("seed", SEEDS)


@needs_worker
@pytest.mark.parametrize("kind", ["lines", "band", "step"])
@each
def test_lines_break_at_empty_readings_and_keep_every_other_one(drawn, kind, seed):
    path, d = drawn[f"{kind}-{seed}"]
    rows = raw(path)
    for arm in ("alpha", "beta"):
        by_x = readings(rows, arm)
        want, cur = [], []
        for x, vs in [*by_x.items(), (None, [])]:
            if vs:
                cur.append((x, statistics.fmean(vs)))
            else:
                want += [cur] if cur else []
                cur = []
        got = runs(of_arm([i for i in d["lines"] if i[1]], arm))
        assert [[x for x, _ in seg] for seg in got] == [[x for x, _ in seg] for seg in want]
        for a, b in zip(got, want):
            assert all(close(p[1], q[1]) for p, q in zip(a, b))


@needs_worker
@each
def test_a_band_covers_only_measured_stretches_at_the_right_height(drawn, seed):
    path, d = drawn[f"band-{seed}"]
    rows = raw(path)
    for arm in ("alpha", "beta"):
        by_x = readings(rows, arm)
        spread = {
            x: (
                statistics.fmean(vs) - statistics.stdev(vs),
                statistics.fmean(vs) + statistics.stdev(vs),
            )
            for x, vs in by_x.items()
            if len(vs) > 1
        }
        seen = set()
        for ring in of_arm(d["fills"], arm):
            xs = sorted({x for x, _y in ring})
            assert not [x for x in by_x if x not in spread and xs[0] <= x <= xs[-1]]
            for x in xs:
                ys = [y for a, y in ring if a == x]
                assert close(min(ys), spread[x][0]) and close(max(ys), spread[x][1]), (arm, x)
            seen.update(xs)
        assert seen == set(spread)


@needs_worker
@pytest.mark.parametrize("kind", ["lines", "band", "grouped", "beside", "stacked", "hist"])
@each
def test_the_legend_names_each_colour_after_what_is_drawn_in_it(drawn, kind, seed):
    """上面各条按图元的名字核了数据；这里核读者看到的那条路：颜色 → 图例上的名字 → 就是这个图元的组。"""
    path, d = drawn[f"{kind}-{seed}"]
    field = {"lines": "arm", "band": "arm", "grouped": "dose", "hist": "dose"}.get(kind)
    names = {row[field] for row in raw(path) if row["v"]} if field else {"sand", "silt", "clay"}
    legend = {}
    for text, (colour,) in d["legend"]:
        assert colour not in legend, "两项同色，分不清"
        legend[colour] = text
    assert set(legend.values()) == names
    seen = set()
    for label, colours in d["colours"]:
        ((colour,), group) = colours, label.split(" | ")[1]
        assert legend[colour] == group
        seen.add(group)
    assert seen == names


@needs_worker
@each
def test_columns_with_units_keep_their_own_colour_and_unit(drawn, seed):
    """图例文字补过单位、与列名不同：按颜色找到线，线上的数要是那一列的，单位也要是那一列的。"""
    path, d = drawn[f"units-{seed}"]
    rows = raw(path)
    colour_of = {label: colour for label, (colour,) in d["colours"]}
    line_of = {colour_of[label]: pts for label, pts in d["lines"]}
    assert len(line_of) == len(d["legend"]) == 4
    left = {c for c in rows[0] if c != "t"}
    for text, (colour,) in d["legend"]:
        name, unit = text.rstrip(")").split(" (")
        column = f"{name}_{unit}"
        left.remove(column)
        assert all(
            close(y, float(row[column])) for (_x, y), row in zip(line_of[colour], rows, strict=True)
        )
    assert not left


def named_tick(ticks, lo, hi):
    names = [t.splitlines()[0] for p, t in ticks if lo <= p <= hi and t]
    assert len(names) == 1, (lo, hi, ticks)
    return names[0]


@needs_worker
@each
def test_each_bar_stands_over_its_own_name(drawn, seed):
    path, d = drawn[f"bars-{seed}"]
    want = {}
    for row in raw(path):
        if row["v"]:
            want.setdefault(row["arm"], []).append(float(row["v"]))
    got = {
        named_tick(d["xticks"], lo, hi): (bottom, top)
        for _label, bars in d["bars"]
        for lo, hi, bottom, top in bars
    }
    assert set(got) == set(want)
    for name, (bottom, top) in got.items():
        assert bottom == 0 and close(top, statistics.fmean(want[name])), name


def side_by_side(d, names):
    """`{(类别, 系列): (底, 顶)}`：每根柱归到离它最近的类别名；同一类别里各系列依次排开、一样宽、互不重叠。"""
    ticks = [(p, t.splitlines()[0]) for p, t in d["xticks"] if t]
    got, room = {}, {}
    for k, name in enumerate(names):
        for lo, hi, bottom, top in of_arm(d["bars"], name):
            at, cat = min(ticks, key=lambda t: abs(t[0] - (lo + hi) / 2))
            assert at - 0.5 < lo < hi < at + 0.5
            assert (cat, name) not in got
            got[cat, name] = bottom, top
            room.setdefault(cat, []).append((k, lo, hi))
    widths = [hi - lo for spans in room.values() for _, lo, hi in spans]
    assert max(widths) - min(widths) < 1e-9
    for spans in room.values():
        for (_, _, right), (_, left, _) in zip(spans, spans[1:]):
            assert right <= left + 1e-9
    return got


@needs_worker
@each
def test_grouped_bars_stand_in_their_own_category_without_overlap(drawn, seed):
    path, d = drawn[f"grouped-{seed}"]
    want = {}
    for row in raw(path):
        if row["v"]:
            want.setdefault((row["arm"], row["dose"]), []).append(float(row["v"]))
    arms = sorted({g for _, g in want}, key=("ctrl", "low", "high").index)
    # 组的次序按表里第一次出现；这里只要求各组不重叠，故按画出来的左右排
    arms.sort(key=lambda g: min(lo % 1 for lo, *_ in shifted(of_arm(d["bars"], g))))
    got = side_by_side(d, arms)
    assert set(got) == set(want)
    for key, (bottom, top) in got.items():
        assert bottom == 0 and close(top, statistics.fmean(want[key])), key


def shifted(bars):
    """类别位置是整数：左边加半格，同一类别里的先后就是小数部分的大小。"""
    return [(lo + 0.5, hi + 0.5) for lo, hi, _bottom, _top in bars]


@needs_worker
@each
def test_parts_side_by_side_follow_the_row_and_the_column(drawn, seed):
    path, d = drawn[f"beside-{seed}"]
    parts = ("sand", "silt", "clay")
    got = side_by_side(d, parts)
    want = {(row["site"], p): float(row[p]) for row in raw(path) for p in parts}
    assert set(got) == set(want)
    for key, (bottom, top) in got.items():
        assert bottom == 0 and close(top, want[key]), key


@needs_worker
@each
def test_each_histogram_bar_counts_the_readings_between_its_own_edges(drawn, seed):
    path, d = drawn[f"hist-{seed}"]
    want = {}
    for row in raw(path):
        if row["v"]:
            want.setdefault(row["dose"], []).append(float(row["v"]))
    every = sorted(v for vs in want.values() for v in vs)
    q1, _, q3 = statistics.quantiles(every, n=4, method="inclusive")
    n_bins = math.ceil((every[-1] - every[0]) / (2 * (q3 - q1) * len(every) ** (-1 / 3)))
    assert len(d["bars"]) == len(want)
    for dose, vals in want.items():
        bars = of_arm(d["bars"], dose)
        assert len(bars) == n_bins
        assert close(bars[0][0], every[0]) and close(bars[-1][1], every[-1])
        assert all(close(a[1], b[0]) for a, b in zip(bars, bars[1:]))
        slack = (every[-1] - every[0]) * 1e-9  # 最小、最大的读数正好在两头的边上
        for k, (lo, hi, bottom, top) in enumerate(bars):
            left = lo - slack if k == 0 else lo
            right = hi + slack if k == n_bins - 1 else hi
            assert bottom == 0 and top == sum(left <= v < right for v in vals), (dose, k)


def by_arm(path):
    want = {}
    for row in raw(path):
        if row["v"]:
            want.setdefault(row["arm"], []).append(float(row["v"]))
    return want


@needs_worker
@each
def test_each_box_shows_its_own_quartiles_whiskers_and_every_outlier(drawn, seed):
    path, d = drawn[f"box-{seed}"]
    want = by_arm(path)
    outliers = 0
    lines = [pts for _label, pts in d["lines"]]
    boxes = [pts for pts in lines if len(pts) == 5 and pts[0] == pts[-1]]
    assert len(boxes) == len(want)
    for box in boxes:
        lo, hi = min(x for x, _ in box), max(x for x, _ in box)
        vals = want.pop(named_tick(d["xticks"], lo, hi))
        q1, med, q3 = statistics.quantiles(vals, n=4, method="inclusive")
        assert close(min(y for _, y in box), q1) and close(max(y for _, y in box), q3)
        reach = 1.5 * (q3 - q1)
        inside = [v for v in vals if q1 - reach <= v <= q3 + reach]
        out = sorted(set(vals) - set(inside))
        outliers += len(out)
        mine = [pts for pts in lines if pts is not box and pts and lo <= pts[0][0] <= hi]
        flat = [pts[0][1] for pts in mine if len(pts) == 2 and pts[0][1] == pts[1][1]]
        assert len(flat) == 3 and all(
            close(a, b) for a, b in zip(sorted(flat), (min(inside), med, max(inside)))
        )
        # 竖着的两条是须，从箱体的边走到箱内最远的读数
        whiskers = sorted(
            [y for _, y in pts]
            for pts in mine
            if len(pts) == 2 and pts[0][0] == pts[1][0] and not {y for _, y in pts} <= set(out)
        )
        assert len(whiskers) == 2
        for got, ends in zip(whiskers, ((q1, min(inside)), (q3, max(inside)))):
            assert all(close(a, b) for a, b in zip(got, ends))
        rest = [pts for pts in mine if {y for _, y in pts} <= set(out)]
        assert sorted(y for pts in rest for _, y in pts) == out
    assert not want and outliers >= 2


@needs_worker
@each
def test_each_violin_follows_the_density_of_its_own_readings(drawn, seed):
    path, d = drawn[f"violin-{seed}"]
    want = by_arm(path)
    assert len(d["fills"]) == len(want)
    for _label, (ring,) in d["fills"]:
        lo, hi = min(x for x, _ in ring), max(x for x, _ in ring)
        vals = want.pop(named_tick(d["xticks"], lo, hi))
        sides = {}
        for x, y in ring:
            sides.setdefault(y, []).append(x)
        assert close(min(sides), min(vals)) and close(max(sides), max(vals))
        bw = statistics.stdev(vals) * len(vals) ** -0.2
        dens = {y: sum(math.exp(-(((y - v) / bw) ** 2) / 2) for v in vals) for y in sides}
        top = max(dens.values())
        for y, xs in sides.items():
            assert math.isclose((max(xs) - min(xs)) / (hi - lo), dens[y] / top, abs_tol=1e-9), y
    assert not want


@needs_worker
@each
def test_stacked_parts_follow_the_row_and_the_column(drawn, seed):
    path, d = drawn[f"stacked-{seed}"]
    rows = {row["site"]: row for row in raw(path)}
    parts = ("sand", "silt", "clay")
    seen = set()
    for part in parts:
        for lo, hi, bottom, top in of_arm(d["bars"], part):
            name = named_tick(d["xticks"], lo, hi)
            assert close(top - bottom, float(rows[name][part])), (name, part)
            seen.add((name, part))
        assert len({s for s in seen if s[1] == part}) == len(rows)
    for name, row in rows.items():
        tops = [
            top
            for _label, bars in d["bars"]
            for lo, hi, _bottom, top in bars
            if named_tick(d["xticks"], lo, hi) == name
        ]
        assert close(max(tops), sum(float(row[p]) for p in parts)), name


@needs_worker
@each
def test_each_heatmap_cell_sits_at_its_row_and_column_names(drawn, seed):
    path, d = drawn[f"heatmap-{seed}"]
    ((bottom, left, z),) = d["meshes"]
    rows = raw(path)
    seen = 0
    for i, line in enumerate(z):
        gene = named_tick(d["yticks"], left[i][1], left[i + 1][1])
        row = next(r for r in rows if r["gene"] == gene)
        for j, v in enumerate(line):
            text = row[named_tick(d["xticks"], bottom[j][0], bottom[j + 1][0])]
            assert (v is None) if text == "" else close(v, float(text)), (gene, j)
            seen += 1
    assert seen == len(rows) * (len(rows[0]) - 1)


@needs_worker
@each
def test_a_field_cell_covers_one_measured_position_and_no_empty_one(drawn, seed):
    path, d = drawn[f"field-{seed}"]
    rows = raw(path)
    if not d["meshes"]:
        assert seed % 2, "位置都写了就该画得成网格"
        return
    ((bottom, left, z),) = d["meshes"]
    cells = [
        (bottom[j][0], bottom[j + 1][0], left[i][1], left[i + 1][1], v)
        for i, line in enumerate(z)
        for j, v in enumerate(line)
        if v is not None
    ]
    where = [(float(r["x_nm"]), float(r["y_nm"]), r["Ra_nm"]) for r in rows]
    assert len(cells) == sum(c != "" for _x, _y, c in where)
    for a, b, c, e, v in cells:
        assert b - a == pytest.approx(2.5) and e - c == pytest.approx(1.5)
        ((_, _, text),) = [w for w in where if a < w[0] < b and c < w[1] < e]
        assert text != "" and close(v, float(text))


# --------------------------------------------------------------------------- 点、误差棒、分布、拟合、配对、分峰
def grouped(path, *keys, value="v"):
    out = {}
    for row in raw(path):
        if row[value] and all(row[k] for k in keys):
            out.setdefault(tuple(row[k] for k in keys), []).append(float(row[value]))
    return out


def near(a, b, rel=1e-9):
    a, b = sorted(a), sorted(b)
    return len(a) == len(b) and all(
        math.isclose(x, y, rel_tol=rel, abs_tol=1e-12) for x, y in zip(a, b)
    )


def t95(df):
    """双侧 95% 的 t 临界值：对密度做辛普森积分，再二分，不查表。"""
    c = math.exp(math.lgamma((df + 1) / 2) - math.lgamma(df / 2)) / math.sqrt(df * math.pi)

    def half(t, n=2000):
        f = [c * (1 + (t * i / n) ** 2 / df) ** (-(df + 1) / 2) for i in range(n + 1)]
        return t / n / 3 * (f[0] + f[-1] + 4 * sum(f[1:-1:2]) + 2 * sum(f[2:-1:2]))

    lo, hi = 0.0, 20.0
    for _ in range(40):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if half(mid) < 0.475 else (lo, mid)
    return lo


def spread_of(vals, how):
    """`(中心, 下端, 上端)`；只有一个读数时没有误差。"""
    if how == "median_iqr":
        if len(vals) == 1:
            return vals[0], vals[0], vals[0]
        q1, med, q3 = statistics.quantiles(vals, n=4, method="inclusive")
        return med, q1, q3
    m = statistics.fmean(vals)
    if len(vals) < 2:
        return m, None, None
    half = statistics.stdev(vals)
    if how != "mean_sd":
        half /= math.sqrt(len(vals))
    if how == "mean_ci95":
        half *= t95(len(vals) - 1)
    return m, m - half, m + half


def how_of(seed):
    return ("mean_sd", "mean_sem", "mean_ci95", "median_iqr")[seed % 4]


#: 产品的 t 临界值写到四位小数
T_ROUNDING = 1e-4


@needs_worker
@each
def test_dots_means_and_error_bars_belong_to_their_own_cell(drawn, seed):
    path, d = drawn[f"dots-{seed}"]
    want = grouped(path, "arm", "dose")
    ticks = [(p, t.splitlines()[0]) for p, t in d["xticks"] if t]
    assert len(ticks) == 3
    middles = {}
    for dose in ("ctrl", "drug"):
        dots, bars = of_arm(d["points"], dose), of_arm(d["errors"], dose)
        means = runs(of_arm(d["lines"], dose))
        assert len(means) == len(bars) == 3
        for at, arm in ticks:
            vals = want.pop((arm, dose))
            mine = [(x, y) for x, y in dots if abs(x - at) < 0.5]
            assert near([y for _, y in mine], vals), (arm, dose)
            mid, low, high = spread_of(vals, how_of(seed))
            ((left, a), (right, b)) = next(m for m in means if abs(m[0][0] - at) < 0.5)
            assert a == b and close(a, mid) and left < right
            middles.setdefault(arm, []).append((left, right))
            ((x0, y0), (x1, y1)) = next(b for b in bars if abs(b[0][0] - at) < 0.5)
            assert x0 == x1 and close(x0, (left + right) / 2)
            assert near([y0, y1], [low, high], rel=(high - low) / abs(low) * T_ROUNDING + 1e-9)
            assert left - 0.1 < min(x for x, _ in mine) <= max(x for x, _ in mine) < right + 0.1
    assert not want
    for (_, right), (left, _) in map(sorted, middles.values()):
        assert right < left  # 两组并排，不叠


@needs_worker
@each
def test_a_given_error_column_stays_with_its_own_row(drawn, seed):
    path, d = drawn[f"given-{seed}"]
    ((_, dots),), ((_, bars),) = d["points"], d["errors"]
    rows = {row["arm"]: row for row in raw(path)}
    assert len(dots) == len(rows) and len(bars) == len(rows) - 1
    for x, y in dots:
        row = rows[named_tick(d["xticks"], x - 0.5, x + 0.5)]
        assert close(y, float(row["v"]))
        mine = [b for b in bars if b[0][0] == x]
        if not row["sd"]:
            assert not mine  # 没给误差的不能画一条零长的线冒充
            continue
        (((_, y0), (_, y1)),) = mine
        assert near([y0, y1], [y - float(row["sd"]), y + float(row["sd"])])


@needs_worker
@each
def test_trend_error_bars_and_dots_sit_at_their_own_position(drawn, seed):
    path, d = drawn[f"spread-{seed}"]
    want = grouped(path, "arm", "t")
    for arm in ("alpha", "beta"):
        cells = {float(t): vs for (a, t), vs in want.items() if a == arm}
        dots = [p for label, pts in d["points"] if arm in label.split(" | ") for p in pts]
        assert near([y for _, y in dots], [v for vs in cells.values() for v in vs])
        bars = {b[0][0]: b for b in of_arm(d["errors"], arm)}
        for x, vals in cells.items():
            assert near([y for a, y in dots if a == x], vals)
            _, low, high = spread_of(vals, how_of(seed))
            if low is None:
                assert x not in bars
            elif low != high:
                ends = [y for _, y in bars.pop(x)]
                assert near(ends, [low, high], rel=(high - low) / abs(low) * T_ROUNDING + 1e-9)
        assert not [x for x in bars if len(cells.get(x, ())) != 1]


@needs_worker
@each
def test_steps_hold_each_reading_until_the_next_position(drawn, seed):
    _, d = drawn[f"step-{seed}"]
    assert set(d["steps"]) == {"steps-post"}


@needs_worker
@each
def test_a_cumulative_curve_rises_by_one_share_at_every_reading(drawn, seed):
    path, d = drawn[f"cdf-{seed}"]
    want = grouped(path, "dose")
    assert len(d["lines"]) == len(want) and set(d["steps"]) == {"steps-post"}
    for (dose,), vals in want.items():
        pts = of_arm(d["lines"], dose)
        assert pts[0][1] == 0 and pts[-1][1] == 1
        for v in vals:
            top = max(y for x, y in pts if x <= v)
            assert close(top, sum(w <= v for w in vals) / len(vals))
        assert set(x for x, _ in pts) == set(vals)


@needs_worker
@each
def test_a_density_curve_is_the_density_of_its_own_readings(drawn, seed):
    path, d = drawn[f"density-{seed}"]
    want = grouped(path, "dose")
    assert len(d["lines"]) == len(want)
    for (dose,), vals in want.items():
        kernel = statistics.NormalDist(0, statistics.stdev(vals) * len(vals) ** -0.2)
        pts = of_arm(d["lines"], dose)
        assert pts[0][0] < min(vals) and pts[-1][0] > max(vals)
        for x, y in pts:
            assert math.isclose(y, statistics.fmean(kernel.pdf(x - v) for v in vals), rel_tol=1e-7)
        area = sum((b[0] - a[0]) * (a[1] + b[1]) / 2 for a, b in zip(pts, pts[1:]))
        assert area == pytest.approx(1, abs=0.01)


@needs_worker
@each
def test_a_fit_uses_only_complete_pairs_of_its_own_group(drawn, seed):
    path, d = drawn[f"fit-{seed}"]
    logs = (seed % 4 in (1, 2), seed % 4 in (1, 3))
    see = lambda v, log: math.log10(v) if log else v  # noqa: E731
    for arm in ("ctrl", "drug"):
        pairs = [
            (float(row["dose"]), float(row["v"]))
            for row in raw(path)
            if row["arm"] == arm and row["dose"] and row["v"]
        ]
        dots = [tuple(p) for p in of_arm(d["points"], arm)]
        assert len(dots) == len(pairs)
        assert all(close(a, b) for p, q in zip(sorted(dots), sorted(pairs)) for a, b in zip(p, q))
        xs, ys = ([see(p[i], logs[i]) for p in pairs] for i in (0, 1))
        slope, cut = statistics.linear_regression(xs, ys)
        line = of_arm(d["lines"], arm)
        assert close(line[0][0], min(p[0] for p in pairs))
        assert close(line[-1][0], max(p[0] for p in pairs))
        for x, y in line:
            fitted = cut + slope * see(x, logs[0])
            assert math.isclose(see(y, logs[1]), fitted, rel_tol=1e-6, abs_tol=1e-9)


@needs_worker
@each
def test_pairs_join_the_two_readings_of_one_subject(drawn, seed):
    path, d = drawn[f"paired-{seed}"]
    by_mouse = {}
    for row in raw(path):
        if row["v"]:
            by_mouse.setdefault(row["mouse"], {})[row["phase"]] = float(row["v"])
    at = {t.splitlines()[0]: p for p, t in d["xticks"] if t}
    assert set(at) == {"pre", "post"}
    both = {m: v for m, v in by_mouse.items() if len(v) == 2}
    assert len(both) < len(by_mouse)
    joined = {label.split(" | ")[1]: pts for label, pts in d["lines"] if " | " in label}
    assert set(joined) == set(both)
    for mouse, pts in joined.items():
        got = {x: y for x, y in pts}
        assert set(got) == set(at.values())
        assert all(close(got[at[p]], v) for p, v in both[mouse].items()), mouse
    dots = [p for _, pts in d["points"] for p in pts]
    (means,) = [runs(pts) for label, pts in d["lines"] if " | " not in label]
    for phase, x in at.items():
        vals = [v[phase] for v in by_mouse.values() if phase in v]
        assert near([y for a, y in dots if a == x], vals)
        ((_, a), (_, b)) = next(m for m in means if m[0][0] < x < m[1][0])
        assert a == b and close(a, statistics.fmean(vals))


@needs_worker
@each
def test_each_interval_sits_on_the_row_of_its_own_name(drawn, seed):
    path, d = drawn[f"forest-{seed}"]
    rows = {row["gene"]: row for row in raw(path)}
    ((_, dots),) = d["points"]
    spans = [s for _, pts in d["lines"] for s in runs(pts) if len(s) == 2 and s[0][1] == s[1][1]]
    for x, y in dots:
        row = rows.pop(named_tick(d["yticks"], y - 0.5, y + 0.5))
        assert close(x, float(row["est"]))
        (span,) = [s for s in spans if s[0][1] == y]
        assert close(span[0][0], float(row["lo"])) and close(span[1][0], float(row["hi"]))
    assert not rows


@needs_worker
@each
def test_peaks_stand_on_the_background(drawn, seed):
    path, d = drawn[f"peaks-{seed}"]
    rows = raw(path)
    lift = {"C-C": 1, "C-O": 1} if seed % 2 == 0 else {}  # 峰列不含背景时要抬到背景上
    want = lambda col: [float(r[col]) + lift.get(col, 0) * float(r["Background"]) for r in rows]  # noqa: E731
    for col in ("Background", "Envelope", "C-C", "C-O"):
        pts = of_arm(d["lines"], col)
        assert [x for x, _ in pts] == [float(r["eV"]) for r in rows]
        assert all(close(y, w) for (_, y), w in zip(pts, want(col))), col
    assert near([y for _, y in of_arm(d["points"], "Raw")], want("Raw"))
    assert len(d["fills"]) == 2
    floor = dict(zip([float(r["eV"]) for r in rows], want("Background")))
    for col in ("C-C", "C-O"):
        top = dict(zip(floor, want(col)))
        for ring in of_arm(d["fills"], col):
            assert {x for x, _ in ring} == set(floor)
            for x, y in ring:
                assert close(y, floor[x]) or close(y, top[x])


def test_the_tables_really_have_gaps():
    """随机表里真的有空读数，否则上面的断言是空的。"""
    for kind in ("lines", "step", "band", "spread", "fit", "heatmap", "field"):
        assert any("" in row for seed in SEEDS for row in table(kind, seed)[1]), kind
