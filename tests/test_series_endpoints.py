"""Agent 锚点 `first` / `last`（element 锚点，ADR 0208）的数据源：`pathgeom.series_endpoints` → manifest 元素的
`endpoints` → `vectorscene.element_endpoint`。用**真实 matplotlib 图**造 manifest（不用合成几何）：端点必须落在
序列原始数据的首个 / 末个有限点上，不被抽稀、NaN 拆段、`fillstyle` 半片标记带偏。"""

import numpy as np
import pytest

pytest.importorskip("matplotlib")
import matplotlib  # noqa: E402

matplotlib.use("Agg")
import sys  # noqa: E402
from pathlib import Path as FsPath  # noqa: E402

import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker  # noqa: E402
from matplotlib.path import Path  # noqa: E402

from tavotto.engine import vectorscene  # noqa: E402

# manifest / overrides 是 worker 侧模块（按顶层名互相 import），要把 engine 目录放进 sys.path 才进得来
sys.path.insert(0, str(FsPath(__file__).resolve().parent.parent / "src" / "tavotto" / "engine"))
import manifest  # noqa: E402
import overrides  # noqa: E402

MM = 100.0  # 页面毫米 = 图幅分数 × 100（子图放在 (0,0)、100×100）
PANEL = {"x": 0.0, "y": 0.0, "w": MM, "h": MM}


def _build(draw):
    fig, ax = plt.subplots(figsize=(4, 4))
    ax.set_xlim(-1, 6)
    ax.set_ylim(-1, 6)
    draw(ax)
    st = overrides.FigState(fig)
    manifest.instrument(st)
    m = manifest.build_manifest(st, "T")
    fig.canvas.draw()
    return fig, ax, m


def _page(fig, ax, xy):
    px, py = ax.transData.transform(xy)
    return (px / fig.bbox.width * MM, (1 - py / fig.bbox.height) * MM)


def _resolve(m, gid, point):
    panels = {"P1": {"panel": PANEL, "draw_manifest": m, "requests": [], "data_points": []}}
    at = {"anchor": {"element": {"panel": "P1", "gid": gid, "point": point}}}
    r = vectorscene.solve(
        [{"kind": "shape", "name": "s", "at": at, "size_mm": [1, 1]}],
        panels,
        measure=lambda *a: 10.0,
    )
    return r


def _center(r):
    assert r["ok"], r
    s = r["objects"][0]
    return (s["x"] + s["w"] / 2, s["y"] + s["h"] / 2)


def _check(m, fig, ax, gid, first, last):
    for point, xy in (("first", first), ("last", last)):
        assert _center(_resolve(m, gid, point)) == pytest.approx(_page(fig, ax, xy), abs=0.05)


def _line_gid(m):
    return next(e["gid"] for e in m["elements"] if e["role"] == "line")


@pytest.mark.parametrize("fillstyle", ["left", "full", "bottom"])
def test_marker_only_line_endpoints_are_the_data_points_even_with_half_markers(fillstyle):
    xs, ys = [0.5, 2.0, 3.5, 5.0], [0.5, 4.0, 1.0, 5.0]
    fig, ax, m = _build(
        lambda a: a.plot(xs, ys, linestyle="none", marker="o", ms=14, fillstyle=fillstyle)
    )
    _check(m, fig, ax, _line_gid(m), (0.5, 0.5), (5.0, 5.0))
    plt.close(fig)


def test_single_point_marker_series_has_the_same_first_and_last():
    fig, ax, m = _build(
        lambda a: a.plot([2.0], [3.0], linestyle="none", marker="o", ms=14, fillstyle="left")
    )
    gid = _line_gid(m)
    a, b = _center(_resolve(m, gid, "first")), _center(_resolve(m, gid, "last"))
    assert a == pytest.approx(b)
    assert a == pytest.approx(_page(fig, ax, (2.0, 3.0)), abs=0.05)
    plt.close(fig)


def test_nan_separated_isolated_endpoints_are_still_the_endpoints():
    nan = float("nan")
    fig, ax, m = _build(lambda a: a.plot([0, 1, nan, 3], [0, 1, nan, 5], "-o"))
    _check(m, fig, ax, _line_gid(m), (0.0, 0.0), (3.0, 5.0))
    plt.close(fig)
    fig, ax, m = _build(lambda a: a.plot([nan, 1, 2, 3], [nan, 1, 3, 2], "-o"))
    _check(m, fig, ax, _line_gid(m), (1.0, 1.0), (3.0, 2.0))
    plt.close(fig)
    # 孤立的首点：NaN 把第 0 个点隔成一条单点子路径
    fig, ax, m = _build(lambda a: a.plot([0, nan, 2, 3], [4, nan, 1, 2], "-"))
    _check(m, fig, ax, _line_gid(m), (0.0, 4.0), (3.0, 2.0))
    plt.close(fig)


def test_plain_rising_line_last_is_not_the_box_east_point():
    fig, ax, m = _build(lambda a: a.plot(np.linspace(0, 5, 50), np.linspace(0, 5, 50)))
    gid = _line_gid(m)
    _check(m, fig, ax, gid, (0.0, 0.0), (5.0, 5.0))
    east = _center(_resolve(m, gid, "e"))
    assert abs(east[1] - _page(fig, ax, (5.0, 5.0))[1]) > 5  # 外框 e 点在右边中点，差得远
    plt.close(fig)


def test_composite_scatter_markers_and_unordered_scatter():
    def draw(a):
        # 复合标记：两个分离的子路径（环 + 中心方块），一颗标记 = 多条轮廓
        ring = Path.unit_circle()
        sq = Path.unit_rectangle()
        comp = Path.make_compound_path(ring, Path(sq.vertices * 0.4 - 0.2, sq.codes))
        a.scatter([0.5, 3.0, 5.0], [0.5, 4.0, 5.0], s=200, marker=comp)
        a.scatter([2.0], [2.0], s=300, marker="P")

    fig, ax, m = _build(draw)
    sc = [e["gid"] for e in m["elements"] if e["role"] == "scatter"]
    _check(m, fig, ax, sc[0], (0.5, 0.5), (5.0, 5.0))
    _check(m, fig, ax, sc[1], (2.0, 2.0), (2.0, 2.0))
    plt.close(fig)


def test_log_axis_line_endpoints():
    def draw(a):
        a.set_xscale("log")
        a.set_xlim(0.1, 100)
        a.xaxis.set_major_formatter(matplotlib.ticker.NullFormatter())
        a.plot([0.5, 5, 50], [1, 3, 5])

    fig, ax, m = _build(draw)
    _check(m, fig, ax, _line_gid(m), (0.5, 1.0), (50.0, 5.0))
    plt.close(fig)


def test_non_series_elements_have_no_endpoints_and_error():
    fig, ax, m = _build(lambda a: (a.plot([0, 1], [0, 1], label="x"), a.legend(), a.bar([2], [2])))
    for e in m["elements"]:
        if e["role"] not in ("line", "scatter"):
            assert "endpoints" not in e
    for e in m["elements"]:
        if e["role"] in ("legend", "axes", "bar_series"):
            r = _resolve(m, e["gid"], "last")
            assert not r["ok"] and r["errors"][0]["detail"] == "no_data_points"
    plt.close(fig)


def test_manifest_without_endpoints_is_refused_not_guessed():
    fig, ax, m = _build(lambda a: a.plot([0, 1, 2], [0, 1, 2], "-o"))
    for e in m["elements"]:
        e.pop("endpoints", None)
    r = _resolve(m, _line_gid(m), "last")
    assert not r["ok"] and r["errors"][0]["detail"] == "no_data_points"
    plt.close(fig)


# ---- 端点文字的自动让位：缺省不压数据 ----
from tavotto.engine import agentobjects, vectorcheck  # noqa: E402

PAGE = {"w": 120.0, "h": 120.0}


def _text_at(m, gid, point, **extra):
    panels = {"P1": {"panel": PANEL, "draw_manifest": m, "requests": [], "data_points": []}}
    item = {
        "kind": "text",
        "name": "t",
        "text": "plateau",
        "at": {"anchor": {"element": {"panel": "P1", "gid": gid, "point": point}}},
        **extra,
    }
    solved = vectorscene.solve([item], panels, measure=lambda *a: 14.0, page=PAGE)
    assert solved["ok"], solved
    checked = agentobjects.validate_new_objects(solved["objects"])
    v = vectorcheck.check(solved, checked["objects"], panels, [item], page=PAGE)
    o = solved["objects"][0]
    data = [f["status"] for f in v["facts"] if f["check"] == "data" and f.get("item") == "t"]
    return (o["x"] + o["w"] / 2, o["y"] + o["h"] / 2), data


def _rising(a):
    a.plot([0, 1, 2, 3, 4, 5], [0, 0.8, 2, 3, 4.2, 5], "-o")


@pytest.mark.parametrize("point,xy", [("last", (5.0, 5.0)), ("first", (0.0, 0.0))])
def test_endpoint_text_defaults_to_a_spot_that_does_not_cover_the_data(point, xy):
    fig, ax, m = _build(_rising)
    gid = _line_gid(m)
    centre, data = _text_at(m, gid, point)
    assert data == ["pass"]
    tx, ty = _page(fig, ax, xy)
    assert abs(centre[0] - tx) <= 12 and abs(centre[1] - ty) <= 12
    plt.close(fig)


def test_explicit_attach_or_offset_is_left_alone():
    fig, ax, m = _build(_rising)
    gid = _line_gid(m)
    tx, ty = _page(fig, ax, (5.0, 5.0))
    # 显式 attach：原样（缺省偏移 0，文字左边中点对在点上）→ 压住数据，核对如实报 fail
    centre, data = _text_at(m, gid, "last", attach="w")
    assert data == ["fail"] and centre[1] == pytest.approx(ty, abs=0.01)
    assert centre[0] > tx
    # 显式 offset_mm：位置照写的算（缺省 attach w）
    panels = {"P1": {"panel": PANEL, "draw_manifest": m, "requests": [], "data_points": []}}
    at = {"anchor": {"element": {"panel": "P1", "gid": gid, "point": "last"}}, "offset_mm": [0, 0]}
    r = vectorscene.solve(
        [{"kind": "text", "name": "t", "text": "x", "at": at}], panels, measure=lambda *a: 14.0
    )
    o = r["objects"][0]
    assert (o["x"], o["y"] + o["h"] / 2) == pytest.approx((tx, ty), abs=0.01)
    # place: fixed 关掉
    _, data = _text_at(m, gid, "last", place="fixed")
    assert data == ["fail"]
    plt.close(fig)


# ---- 遮罩点 ----
def test_masked_scatter_points_are_skipped_for_first_and_last():
    import numpy as np

    def draw(a):
        sc = a.scatter([0, 1, 2, 3, 4], [0, 1, 2, 3, 4], s=100)
        sc.set_offsets(np.ma.masked_array([[0, 0], [1, 1], [2, 2], [3, 3], [4, 4]], dtype=float))
        off = np.ma.masked_array(
            [[0, 0], [1, 1], [2, 2], [3, 3], [4, 4]], mask=[[1, 1], [0, 0], [0, 0], [0, 0], [1, 1]]
        )
        sc.set_offsets(off)

    fig, ax, m = _build(draw)
    sc = next(e["gid"] for e in m["elements"] if e["role"] == "scatter")
    _check(m, fig, ax, sc, (1.0, 1.0), (3.0, 3.0))
    plt.close(fig)


def test_scatter_with_nan_colour_first_and_last_follow_the_drawn_points():
    import numpy as np

    nan = float("nan")

    def draw(a):
        a.scatter([0, 1, 2, 3], [0, 1, 2, 3], c=[nan, 1, 2, nan], s=100)

    fig, ax, m = _build(draw)
    sc = next(e["gid"] for e in m["elements"] if e["role"] == "scatter")
    ends = next(e for e in m["elements"] if e["gid"] == sc)["endpoints"]
    # 被画出来的是哪些点，端点就是哪两个：与 matplotlib 此刻的 offsets（含遮罩）一致
    offs = np.ma.filled(np.ma.asarray(ax.collections[0].get_offsets(), dtype=float), np.nan)
    good = offs[np.isfinite(offs).all(axis=1)]
    for pt, xy in zip(ends, (good[0], good[-1])):
        assert (pt[0] * fig.bbox.width, (1 - pt[1]) * fig.bbox.height) == pytest.approx(
            tuple(ax.transData.transform(xy)), abs=0.6
        )
    plt.close(fig)


def test_masked_line_data_is_skipped():
    import numpy as np

    y = np.ma.masked_array([0.0, 1.0, 2.0, 3.0, 4.0], mask=[1, 0, 0, 0, 1])
    fig, ax, m = _build(lambda a: a.plot([0, 1, 2, 3, 4], y, "-o"))
    _check(m, fig, ax, _line_gid(m), (1.0, 1.0), (3.0, 3.0))
    plt.close(fig)


# ---- 让位的耗时有界：线段与框解析相交，不取样 ----
def test_far_outlier_segment_is_clipped_analytically(monkeypatch):
    fig, ax, m = _build(_rising)
    gid = _line_gid(m)
    el = next(e for e in m["elements"] if e["gid"] == gid)
    # 轴范围裁掉的远处离群点：manifest 路径里仍是没裁剪的坐标（分数 1e6 → 页面 1e8 mm）
    el["geometry"]["paths"].append({"points": [el["endpoints"][1], [1e6, -1e6]], "closed": False})
    calls = []
    real = vectorscene._seg_touches_box
    monkeypatch.setattr(
        vectorscene, "_seg_touches_box", lambda *a, **k: calls.append(1) or real(*a, **k)
    )
    centre, data = _text_at(m, gid, "last")
    assert data == ["pass"]
    nseg = sum(max(0, len(p["points"]) - 1) for p in el["geometry"]["paths"])
    assert 0 < len(calls) <= 6 * 3 * nseg  # 次数只与线段数有关，与线段长度无关
    plt.close(fig)


def test_segment_box_intersection_is_exact_for_huge_segments():
    t = vectorscene._seg_touches_box
    box = (0.0, 0.0, 10.0, 10.0)
    assert t((-1e9, 5.0), (1e9, 5.0), box, 0.0)  # 穿过
    assert not t((-1e9, 20.0), (1e9, 20.0), box, 0.0)  # 平行、在外
    assert t((-1e9, 10.2), (1e9, 10.2), box, 0.4)  # 外扩后碰到
    assert not t((11.0, 11.0), (1e9, 1e9), box, 0.4)
    assert t((5.0, 5.0), (5.0, 5.0), box, 0.0)  # 退化成点、在内


def test_too_many_segments_fall_back_to_the_first_candidate(monkeypatch):
    fig, ax, m = _build(_rising)
    gid = _line_gid(m)
    monkeypatch.setattr(vectorscene, "_MAX_INK_SEGMENTS", 0)
    calls = []
    monkeypatch.setattr(vectorscene, "_seg_touches_box", lambda *a, **k: calls.append(1) or False)
    _, data = _text_at(m, gid, "last")
    assert calls == []  # 不再逐个比对，直接第一候选；核对如实报告
    plt.close(fig)
