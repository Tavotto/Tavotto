"""同样的墨迹要有一致的版面权重。测最终画出的点、带和区间。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tavotto.engine import layoutdemand, pool


def measure(*data):
    entries = [dict(gid=f"axes_0.element_{i}", **item) for i, item in enumerate(data)]
    main = {"role": "axes", "gid": "axes_0", "bbox": [0.1, 0.2, 0.8, 0.6]}
    return layoutdemand.measure({"elements": entries}, [main]).panel


def fields(**kw):
    return [{"prop": k, "value": v} for k, v in kw.items()]


def path(points, closed=False):
    return {"points": points, "closed": closed}


def band(points):
    return {"role": "fill", "geometry": {"paths": [path(points, True)]}}


def test_closed_area_counts_its_turns_not_two_edges_for_every_reading():
    lower = [[0.9, 0.21], [0.1, 0.21]]
    plain = [[0.1 + 0.8 * i / 300, 0.3 + 0.4 * i / 300] for i in range(301)]
    peaks = [[0.1 + 0.8 * i / 90, 0.3 + 0.44 * (i % 2)] for i in range(91)]
    assert measure(band(plain + lower)) == 1
    assert measure(band(peaks + lower)) == 5
    # 新增的锯齿全部落在轴外，不应放大这条带。
    assert measure(band(plain + [[x + 2, y] for x, y in peaks] + lower)) == 1


@pytest.mark.parametrize("n", [385, 512, 600, 768, 1536])
def test_periodic_paths_do_not_turn_into_straight_lines_when_sampled(n):
    def stroke(yy):
        return {"role": "line", "geometry": {"paths": [path(yy)]}}

    peaks = [[0.1 + 0.8 * i / n, 0.3 + 0.4 * (i % 2)] for i in range(n)]
    assert measure(stroke(peaks)) == 5
    assert measure(band(peaks)) == 5
    assert measure(stroke([[x, 0.3 + (x - 0.1) / 2] for x, _ in peaks])) == 1


def test_sampler_bounds_work_even_when_a_worker_supplies_a_long_path():
    points = range(1_000_000)
    for budget in (1, 2, 3, 4, 27, 383, 384):
        chosen = list(layoutdemand._sample(points, budget))
        assert len(chosen) <= budget
        assert chosen == sorted(set(chosen))
        if budget >= 4:
            assert (chosen[0], chosen[-1]) == (0, len(points) - 1)


@pytest.mark.parametrize(
    "key,edge,width",
    [("facecolor", "none", 0), ("edgecolor", "none", 1), ("linewidth", "#000000", 0)],
)
def test_mixed_face_or_edge_is_not_represented_by_first_invisible_point(key, edge, width):
    style = fields(facecolor="none", edgecolor=edge, linewidth=width)
    next(f for f in style if f["prop"] == key)["mixed"] = True
    assert measure(dict(role="scatter", editable=style, layout_detail=5)) == 5


def test_unpainted_lines_and_zero_width_hollow_points_do_not_take_more_space():
    simple = {"role": "line", "editable": fields(color="#008299")}
    clear = {
        "role": "line",
        "editable": fields(color="none", linestyle="-", marker="None"),
        "layout_detail": 5,
    }
    ring = {
        "role": "scatter",
        "editable": fields(facecolor="none", edgecolor="#012345", linewidth=0),
        "layout_detail": 5,
    }
    assert measure(simple, clear, ring) == 1
    assert measure(simple, dict(ring, editable=fields(facecolor="none", linewidth=1))) == 5
    dots = dict(clear, editable=fields(color="none", marker="o", markerfacecolor="#012345"))
    assert measure(simple, dots) == 5
    invisible = fields(linestyle="None", marker="o", markerfacecolor="none", markeredgecolor="none")
    assert measure(simple, dict(dots, editable=invisible)) == 1


def _parts(**shapes):
    return {"parts": {k: {"shape": [n, 2]} for k, n in shapes.items()}}


@pytest.mark.parametrize("role", ["bar_series", "stem_series", "errorbar"])
@pytest.mark.parametrize("shown,level", [(3, 1), (9, 3), (19, 5)])
def test_series_with_a_zoomed_view_counts_only_visible_intervals(role, shown, level):
    xs = [0.12 + i * 0.03 + (2 if i >= shown else 0) for i in range(24)]
    paths = [path([[x, 0.3], [x, 0.6]]) for x in xs]
    if role == "bar_series":
        data = _parts(bars=24)
        paths = [path([[x, 0.3], [x + 0.02, 0.3], [x + 0.02, 0.6], [x, 0.6]], True) for x in xs]
    elif role == "stem_series":
        data = _parts(xy=24)
        paths = [path([[x, 0.3], [x, 0.31]], True) for x in xs] + paths
    else:
        # 横纵两个不确定区间、四组线帽，共用同一个观测。
        data = _parts(points=24, bars=96)
        paths = [path([[0.6, 0.3], [0.7, 0.3]])] * 96 + paths * 2
    element = dict(role=role, geometry={"paths": paths}, data_fingerprint=data)
    assert measure(element) == level
    # 没有完整几何时不把未知的点当成不可见。
    assert measure(dict(element, geometry={"paths": paths[:1]})) == 5


def test_no_axis_endpoint_inside_but_interval_crosses_it():
    lines = [path([[0.15 + i / 32, 0.1], [0.15 + i / 32, 0.91]]) for i in range(20)]
    data = _parts(bars=40)
    assert measure(dict(role="errorbar", geometry={"paths": lines}, data_fingerprint=data)) == 5


def test_without_a_reliable_point_count_do_not_strip_potential_stem_markers():
    outside = [path([[1.1, 0.1], [1.1, 0.91]]) for _ in range(20)]
    geom = {"paths": outside}
    for data in ({}, {"parts": {"xy": {"shape": [20, 3]}}}):
        assert measure(dict(role="stem_series", geometry=geom, data_fingerprint=data)) == 5


WORKER = r"""
import sys, json
sys.path.insert(0, sys.argv[1])
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import manifest, overrides, pathgeom

u, v = np.random.default_rng(76).uniform(.02, .98, (2, 1600))
fig, ax = plt.subplots()
ax.set_xlim(0, 1)
ax.set_ylim(0, 1)
ax.plot(u, v, "o", ms=2)
ax.plot(u, v, "o", ms=2, markevery=500)
ax.plot(u, v, "o", ms=2, markevery=slice(1,8,2))
ax.plot(u, v, "o", ms=2, markevery=[1,3,5])
ax.plot(0*u+.3, 0*v+.7, "o", ms=2)
ax.plot(np.where(np.arange(len(u)) < 3, u, u + 2), v, "o", ms=2)
ax.plot(u, v, "-o", ms=2)
ax.plot(u, v, "-o", ms=2, markevery=500, lw=0)
ax.plot(u, v, "-o", ms=2, markevery=500, color="none", mfc="red")
ax.plot(u, v, "o", ms=2, mfc="none", mec="red", mew=0)
ax.plot(u, v, "o", ms=2, fillstyle="left", markevery=500)
ax.scatter(u, v, s=3)
ax.scatter(u, v, s=3, facecolors="none", edgecolors="red", linewidths=0)
ax.scatter(u, v, s=3, facecolors="none", edgecolors="red", linewidths=1)
ax.scatter(u, v, s=3, facecolors=["none", "red"]*800, linewidths=0)
st=overrides.FigState(fig)
manifest.instrument(st)
def read():
    m=manifest.build_manifest(st,"test")
    rows = [e for e in m["elements"] if e["role"] in ("line","scatter")]
    return [(e["role"], e.get("layout_detail"), bool(e.get("geometry")), e.get("data_fingerprint"))
            for e in rows]
base = read()
overrides.apply(st,[{"gid":"figure","prop":"size_mm","value":[94,77]}])
again = read()
overrides.apply(st,[])
assert base == again == read()
assert pathgeom.MAX_MARKERS == 500
# 这条折线化简后仍有数百个峰。给选择框抽稀也不能只留下波谷。
path = np.column_stack([np.linspace(0, 400, 768), 200*(np.arange(768)%2)])
thin = pathgeom._thin(path)
assert len(thin) <= pathgeom._MAX_POINTS
assert np.array_equal(thin[[0,-1]], path[[0,-1]])
assert (np.diff(thin[:,0])>0).all()
print(json.dumps([[row[:3] for row in base], thin.tolist()]))
"""


def test_actual_marker_positions_after_markevery_and_geometry_limit():
    try:
        worker = pool.find_worker_python()
    except Exception:
        pytest.skip("no worker python with matplotlib")
    r = subprocess.run(
        [worker, "-c", WORKER, str(Path(layoutdemand.__file__).parent)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )
    assert r.returncode == 0, r.stderr[-1200:]
    plots, wave = json.loads(r.stdout.splitlines()[-1])
    assert layoutdemand._curve([path(wave)], (0, 0, 400, 200)) == 5
    lines = [(level, drawn) for role, level, drawn in plots if role == "line"]
    dots = [(level, drawn) for role, level, drawn in plots if role == "scatter"]
    assert lines[0] == (5, False)
    assert lines[1:4] == [(1, True)] * 3
    assert lines[4:6] == [(1, False)] * 2
    assert lines[6][0] is None
    assert lines[7:] == [(1, True), (1, True), (1, False), (1, True)]
    assert dots == [(5, False), (1, False), (5, False), (5, False)]
