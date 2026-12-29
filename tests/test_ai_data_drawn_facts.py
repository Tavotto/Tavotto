"""从原始 CSV 另算一遍，和真正画出来的图元比（ADR 0178 修订 2026-12-29）。

产品里的期望指纹与脚本调用同一批函数，函数错了两边一起错。这里的对照只用标准库读原始文件，**不调用产品的任何取数、汇总函数**；
另一侧是生成的脚本在真 matplotlib 里跑完之后的线、多边形、柱、色块与刻度文字。
表由固定种子随机生成：打乱行序、随机单位倍数、随机缺格（写空或整行没有）。
"""

from __future__ import annotations

import csv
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
KINDS = "units lines band bars grouped stacked beside hist heatmap field box violin".split()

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
    d = {"legend": [], "colours": [], "lines": [[l.get_label(), num(l.get_xydata())] for l in ax.lines], "fills": [], "meshes": [], "bars": []}
    for c in ax.collections:
        if type(c).__name__ == "QuadMesh":
            d["meshes"].append([num(c.get_coordinates()[0]), num(c.get_coordinates()[:, 0]), num(np.ma.asarray(c.get_array()).reshape(c.get_coordinates().shape[0] - 1, -1))])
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

    if kind == "units":
        cols = ["volt_mV", "mass_mg", "gap_nm", "load_kPa"]
        r.shuffle(cols)
        rows = [[t, *(value() for _ in cols)] for t in range(r.randint(5, 9))]
        return ["t", *cols], rows, mk("t.csv", "trend", [("line", "none")], cols, x="t")
    if kind in ("lines", "band"):
        xs = sorted(r.sample(range(0, 40), r.randint(5, 9)))
        reps = 1 if kind == "lines" else 4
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
            [("line", "none")]
            if kind == "lines"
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
@pytest.mark.parametrize("kind", ["lines", "band"])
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


def test_the_tables_really_have_gaps():
    """随机表里真的有空读数，否则上面的断言是空的。"""
    for kind in ("lines", "band", "heatmap", "field"):
        assert any("" in row for seed in SEEDS for row in table(kind, seed)[1]), kind
