"""图内排版（ADR 0199 §十二）：开源侧的认轴、跟随、核对与事务，不要闭源求解器。

真实几何来自 worker 解释器里真渲染的 manifest（一次子进程把几张夹具图的 B0 manifest 都吐出来）；
端到端那几条在 worker 解释器里整段跑 `quicklayout.plan_figure`，求解器换成本文件里一个最小的假求解器。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tavotto.engine import pool, preflight, prohost, quicklayout, quicklayoutfig

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
ENGINE_DIR = SRC / "tavotto" / "engine"

try:
    WORKER_PY = pool.find_worker_python()
except Exception:  # noqa: BLE001 — 没有带 matplotlib 的解释器：真几何用例跳过
    WORKER_PY = None

needs_worker = pytest.mark.skipif(WORKER_PY is None, reason="no worker python with matplotlib")

#: 夹具图（worker 解释器里执行）：维护者 2026-11-23 实例的结构——上排三个示意图（等比例）由一个 (a) 管、
#: 中间两个频率图共用一根色条与一个 supylabel、最下面一块左轴线不齐；外加 twin / inset / 子轴 / 只有一个轴。
FIXTURES = r"""
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

def sample():
    fig = plt.figure(figsize=(86 / 25.4, 132 / 25.4))
    gs = fig.add_gridspec(4, 3, height_ratios=[1, 1, 1, 1.1])
    for i in range(3):
        a = fig.add_subplot(gs[0, i]); a.imshow(np.arange(64).reshape(8, 8) % (i + 3)); a.set_xticks([]); a.set_yticks([])
    b1 = fig.add_subplot(gs[1, :]); b2 = fig.add_subplot(gs[2, :])
    x = np.linspace(0, 1, 30); X, Y = np.meshgrid(x, np.linspace(1.30, 1.38, 20))
    m = b1.pcolormesh(X, Y, np.sin(X * 6) * Y); b2.pcolormesh(X, Y, np.cos(X * 6) * Y)
    fig.colorbar(m, ax=[b1, b2], label="Amp")
    fig.supylabel("Frequency (THz)")
    c = fig.add_axes([0.2, 0.06, 0.7, 0.17]); c.plot(x, x ** 2); c.set_xlabel("Time (ps)"); c.set_ylabel("E")
    fig.text(0.02, 0.97, "(a)"); fig.text(0.02, 0.72, "(b)")
    b2.text(-0.15, 1.0, "(c)", transform=b2.transAxes); fig.text(0.02, 0.24, "(d)")
    return fig

def twin():
    fig, (a, b) = plt.subplots(2, 1, figsize=(4, 5))
    a.plot([1, 2]); t = a.twinx(); t.plot([3, 1]); t.set_ylabel("right")
    b.plot([1, 3]); b.set_ylabel("left")
    return fig

def twin_only():
    fig, a = plt.subplots(figsize=(4, 3))
    a.plot([1, 2]); a.twinx().plot([3, 1])
    return fig

def inset():
    fig, (a, b) = plt.subplots(1, 2, figsize=(6, 3))
    a.plot([1, 2]); b.plot([2, 1]); a.inset_axes([0.55, 0.55, 0.4, 0.4]).plot([1, 3, 2])
    return fig

def secondary():
    fig, (a, b) = plt.subplots(1, 2, figsize=(6, 3))
    a.plot([1, 2]); b.plot([2, 1])
    a.secondary_xaxis("top", functions=(lambda v: 2 * v, lambda v: v / 2)).set_xlabel("top")
    return fig

def stray_labels():
    fig, (a, b) = plt.subplots(1, 2, figsize=(6, 3))
    a.plot([1, 2]); b.plot([2, 1])
    fig.text(0.02, 0.95, "(a)"); fig.text(0.5, 0.95, "(c)")
    return fig

def roomy_stray_axes():
    # 轴里画的「A」「C」：不是从 a 起连续的序列，认不出 → 画布上加 (a)(b)，脚本的字不挪
    fig = roomy()
    for ax, t in zip(fig.axes, "AC"):
        ax.text(-0.1, 1.04, t, transform=ax.transAxes)
    return fig

def roomy_stray_fig():
    # 图级的一个孤零零「(b)」，正落在画布标签要放的地方：不许叠字 → 整份作废
    fig = roomy()
    fig.text(0.1, 0.78, "(b)")
    return fig

def roomy_inset():
    # 左边的轴里有一个 inset；测试里先把它「拖过」（写 position 覆盖），locator 就脱开了
    fig = roomy()
    fig.axes[0].inset_axes([0.5, 0.5, 0.4, 0.4]).plot([0, 1], [1, 0])
    return fig

def oversize():
    # AI 画图常见：图幅很大、二三十 pt 的字，轴标题另推远，最后一格只放图例
    fig, axes = plt.subplots(1, 3, figsize=(14, 7))
    for a in axes[:2]:
        bars = a.bar(range(3), [3e2, 1e2, 2e2], yerr=8, capsize=12, color=["C0", "C1", "C2"])
        a.set_ylabel("Distance", fontsize=36, labelpad=20)
        a.tick_params(labelsize=24, length=8, width=3)
        a.ticklabel_format(axis="y", style="sci", scilimits=(0, 0))
        a.yaxis.offsetText.set_fontsize(24)
    axes[2].set_axis_off()
    axes[2].legend(bars, ["one", "two", "three"], fontsize=30, loc="center", frameon=False)
    fig.subplots_adjust(left=0.12, right=0.98, top=0.7, bottom=0.2, wspace=0.6)
    return fig

def bubbles():
    # 大图幅，气泡面积就是数据
    fig, axes = plt.subplots(1, 2, figsize=(14, 7))
    for a in axes:
        a.scatter([1, 2, 3, 4], [1, 2, 3, 4], s=[100, 400, 900, 1600], linewidths=[1, 2, 3, 4])
        a.tick_params(labelsize=24)
    return fig

def roomy():
    # 两个轴、四周留足了地方：假求解器原样摆回去也能过验收（用来测事务的管线，不测求解）
    fig = plt.figure(figsize=(80 / 25.4, 50 / 25.4))
    for x in (0.16, 0.64):
        ax = fig.add_axes([x, 0.2, 0.3, 0.55]); ax.plot([0, 1], [0, 1]); ax.set_xticks([0, 1]); ax.set_yticks([0, 1])
    return fig

def projected_stacked():
    fig = plt.figure(figsize=(4, 5))
    grid = fig.add_gridspec(2, 3, wspace=.8, hspace=1)
    fig.add_subplot(grid[:, 0], projection="3d")
    for spec in [grid[0, 1:], grid[1, 1], grid[1, 2]]:
        fig.add_subplot(spec).plot([1, 2])
    return fig

def projected_pair():
    fig = plt.figure(figsize=(80 / 25.4, 50 / 25.4))
    ax = fig.add_axes([.12, .25, .25, .4], projection="3d")
    ax.set(xticks=[], yticks=[], zticks=[])
    ax.view_init(elev=22, azim=38)
    ax.plot([0, 1], [1, 2], [3, 1])
    fig.add_axes([.64, .25, .25, .4]).plot([0, 1], [1, 2])
    return fig

def bar_labels():
    # 左：数字紧贴误差棒；右：离得够远，另有一个写在柱子里、一个写在空白处
    fig = plt.figure(figsize=(80 / 25.4, 50 / 25.4))
    for x, gap in ((0.16, 0.3), (0.64, 14)):
        ax = fig.add_axes([x, 0.2, 0.3, 0.55]); ax.set(ylim=(0, 100), yticks=[0, 100])
        ax.bar([0, 1], [40, 55], yerr=[3, 4], capsize=2)
        for i, (v, e) in enumerate(((40, 3), (55, 4))):
            ax.text(i, v + e + gap, str(v), ha="center", va="bottom", fontsize=6)
    ax.text(0, 10, "in", ha="center", fontsize=6); ax.text(0.5, 90, "note", ha="center", fontsize=6)
    return fig

def roomy_labelled():
    fig = roomy()
    for ax, t in zip(fig.axes, "ab"):
        ax.text(-0.3, 1.15, t, transform=ax.transAxes, fontweight="bold")
    return fig
"""

DRIVER = r"""
import json, sys
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2])
import logging; logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
import manifest, overrides
exec(sys.argv[3])

def render_of(fig):
    st = overrides.FigState(fig); manifest.instrument(st)
    def render(patches):
        w = overrides.apply(st, patches) or []
        return {"manifest": manifest.build_manifest(st, "S"), "warnings": [str(x) for x in w]}
    return render

def jsonable(o):
    return json.loads(json.dumps(o, default=float))

mode = sys.argv[4]
if mode == "manifests":
    out = {n: jsonable(render_of(globals()[n]())([])["manifest"]) for n in sys.argv[5].split(",")}
    print(json.dumps(out))
elif mode == "slots":
    from tavotto.engine import quicklayoutfig as q
    def check(manual):
        fig = plt.figure(figsize=(4, 4))
        grid = fig.add_gridspec(2, 3, left=.08, right=.92, bottom=.08, top=.92,
                                wspace=.65, hspace=.9)
        def add(cell):
            return fig.add_axes(cell.get_position(fig).bounds) if manual else fig.add_subplot(cell)
        a = add(grid[:, 0])
        b = add(grid[0, 1:])
        a.imshow([[1, 2]], extent=[0, 1, 0, .33])
        b.imshow([[1, 2]], extent=[0, 1, 0, 3])
        for cell in (grid[1, 1], grid[1, 2]):
            add(cell).plot([1, 2])
        render = render_of(fig)
        def bands(patches):
            res = render(patches)
            assert not res["warnings"], res["warnings"]
            return q.find_subrows(q.analyze(res["manifest"]).mains)
        initial = bands([])
        positions = [dict(gid=f"axes_{i}", prop="position", value=list(ax.get_position().bounds))
                     for i, ax in enumerate(fig.axes)]
        moved = dict(positions[0], value=[.04, .01, .12, .04])
        return [initial, bands(positions), bands([moved]), bands([])]
    print(json.dumps([check(True), check(False)]))
elif mode == "twin_undo":
    def sequence(factory):
        render = render_of(factory())
        def positions(patches):
            out = render(patches)
            assert not out["warnings"], out["warnings"]
            return [[round(x, 7) for x in e["bbox"]]
                    for e in out["manifest"]["elements"] if e["role"] == "axes"]
        a = dict(gid="axes_0", prop="position", value=[.2, .15, .55, .7])
        b = dict(gid="axes_1", prop="position", value=[.2, .15, .55, .7])
        drag = dict(b, value=[.25, .2, .6, .5])
        return [positions(x) for x in ([], [a, b], [], [b, a], [b], [], [a], [a, drag],
                                       [drag, a], [a], [])]
    def upper():
        fig, a = plt.subplots()
        a.twiny()
        return fig
    def shared():
        return plt.subplots(2, 1, sharex=True)[0]
    print(json.dumps([sequence(fn) for fn in (twin_only, upper, shared)]))
elif mode == "multi":  # 两张多子图一起排：外层竖着摞，图内交给 inner(payload)
    from tavotto.engine import quicklayout as ql
    ql.licensed = lambda: True
    exec(sys.argv[5])  # 定义 outer(payload) 与 inner(payload)
    seen = []
    def spy(payload):
        seen.append(jsonable(payload)); return inner(payload)
    rs = [render_of(globals()[n]()) for n in sys.argv[6].split(",")]
    ps = [ql.Panel(key=f"k{i}", rel_id=f"{i}.py", base=[], box=[0, 60 * i, 80, 50], render=r) for i, r in enumerate(rs)]
    try:
        out = ql.plan(ps, [], page={"w": 210, "h": 297, "margin": 0}, target="single", gap_mm=3, label_pt=8,
                      profile={"widths_mm": {"single": 80.0}, "severity": {}}, fix_spec=False, solver=outer,
                      figure_solver=spy if sys.argv[7] == "inner" else None, pro_api=1)
        print(json.dumps(jsonable({"ok": True, "out": out, "seen": seen})))
    except ql.QuickLayoutError as e:
        print(json.dumps({"ok": False, "code": e.code, "refs": list(e.refs)}))
elif mode == "offset":  # 逐份补丁应用，回某个文字的锚点与外框（图幅比例）
    r = render_of(bar_labels()); out = []
    for patches in json.loads(sys.argv[5]):
        e = next(e for e in r(patches)["manifest"]["elements"] if e["gid"] == "axes_0.texts_0")
        out.append({k: e[k] for k in ("anchor", "bbox", "offset_pt")})
    print(json.dumps(jsonable(out)))
elif mode == "compact":
    from tavotto.engine import quicklayout as ql, quicklayoutfig as geom

    def figure():
        fig = plt.figure(figsize=(100/25.4, 60/25.4))
        for i, left in enumerate((.14, .61)):
            ax = fig.add_axes([left, .20, .30, .50])
            ax.plot([0, .5, 1], [1, 0, 1])
            ax.set(xticks=[0, .5, 1], yticks=[0, .5, 1], aspect="equal")
            ax.tick_params(labelsize=7)
            fig.text(.001 + i*.47, .84, "ab"[i], fontsize=8, weight="bold")
        return fig

    def boxes(m):
        return {e["gid"]:e.get("bbox") for e in m["elements"]}

    def info(fig):
        return [(ax.get_xlim(), ax.get_ylim(), ax.get_aspect(),
                ax.get_xticks().tolist(), ax.get_yticks().tolist(),
                ax.lines[0].get_xydata().tolist()) for ax in fig.axes]

    fig = figure()
    r = render_of(fig)
    p = ql.Panel(key="k", rel_id="grid.pdf", base=[], box=[0, 0, 100, 60], render=r)
    ql._render(p, [])
    source, state = p.manifest, info(fig)
    had = ql._clashes(source)
    ql._translate_compound(p, had)
    moved = list(p.patches)
    ql._translate_compound(p, had)
    after = geom.analyze(p.manifest)
    cold = render_of(figure())(moved)
    out = {"before":ql._ink(source), "after":ql._ink(p.manifest),
           "same":info(fig)==state, "stable":moved==p.patches,
           "warnings":cold["warnings"], "replay":boxes(p.manifest)==boxes(cold["manifest"]),
           "fresh":len(ql._fresh(ql._clashes(p.manifest), had)),
           "letters":[lab.letter for lab in after.numbering], "patches":moved}
    undo = r([])
    redo = r(moved)
    out.update(undo=boxes(source)==boxes(undo["manifest"]),
               redo=boxes(cold["manifest"])==boxes(redo["manifest"]))
    print(json.dumps(jsonable(out)))
elif mode == "pads":
    from matplotlib.transforms import ScaledTranslation
    fig, axes = plt.subplots(2, 3)
    for ax in axes.flat:
        ax.set_yticks([0, 1, 2])
    axes[0, 1].yaxis.tick_right()
    axes[0, 2].tick_params(axis="y", pad=6)
    axes[1, 0].yaxis.get_major_ticks()[1].set_pad(5)
    digit = axes[1, 1].get_yticklabels()[1]
    digit.set_transform(digit.get_transform()+ScaledTranslation(.035, 0, fig.dpi_scale_trans))
    axes[1, 2].get_yticklabels()[1].set_x(-.05)
    m = render_of(fig)([])["manifest"]
    print(json.dumps({e["gid"]:e.get("tick_pad_pt") for e in m["elements"] if e["role"]=="ticks"}))
elif mode == "projection":
    from tavotto.engine import quicklayout as ql
    def figure():
        fig = plt.figure(figsize=(72/25.4, 50/25.4))
        ax = fig.add_axes([0.5, .02, .48, .82],projection="3d")
        ax.view_init(elev=30, azim=-60)
        ax.set(xticks=[-1,0,1], yticks=[-1,0,1], zticks=[0,2,4,6], zlabel="Height")
        ax.tick_params(labelsize=7)
        t = np.linspace(0,6,60)
        ax.plot(np.sin(t),np.cos(t),t)
        return fig
    def view(ax):
        return [ax.azim,ax.elev,ax.roll,ax.get_xlim(),ax.get_ylim(),ax.get_zlim()]
    fig = figure()
    r = render_of(fig)
    p = ql.Panel(key="k", rel_id="s.py", base=[], box=[0,0,72,50], render=r)
    ql._render(p,[])
    before = view(fig.axes[0])
    had = ql._clashes(p.manifest)
    ink0 = ql._ink(p.manifest)
    ql._fit_projection(p, had, 4)
    after = view(fig.axes[0])
    ink1 = ql._ink(p.manifest)
    cold = render_of(figure())(p.patches)
    def boxes(m):
        return {e["gid"]:e.get("bbox") for e in m["elements"]}
    saved = list(p.patches)
    ql._fit_projection(p, had, 4)
    print(json.dumps(jsonable({"before":ink0, "after":ink1, "patches":saved,
            "same":before==after,"stable":saved==p.patches, "warnings":cold["warnings"],
            "fresh":len(ql._fresh(ql._clashes(p.manifest),had)),
            "replay":boxes(p.manifest)==boxes(cold["manifest"])})))
elif mode == "corners":
    from tavotto.engine import quicklayout as ql
    def make():
        fig, ax = plt.subplots(figsize=(4, 3))
        ax.set(xticks=[0, 1], yticks=[0, 1], xlim=(0, 1), ylim=(0, 1))
        ax.set_xticklabels(["0.00", "1.00"]); ax.set_yticklabels(["0.00", "1.00"])
        ax.tick_params(axis="both", labelsize=13, pad=2, length=2)
        if sys.argv[5] == "top":
            ax.xaxis.tick_top()
        if sys.argv[5] == "mixed":
            ax.xaxis.get_major_ticks()[1]._apply_params(pad=4)
        return fig, ax
    fig, ax = make()
    r = render_of(fig)
    p = ql.Panel(key="k", rel_id="s.py", base=[], box=[0, 0, 1, 1], render=r)
    ql._render(p, [])
    original = p.manifest
    now = ql._clashes(original)
    had = now if sys.argv[5] == "old" else {}
    saved = (ax.xaxis.get_major_locator(), ax.xaxis.get_major_formatter())
    changed = ql._clear_tick_corners(p, ql._fresh(now, had))
    cold = render_of(make()[0])(p.patches)
    def boxes(m):
        return {e["gid"]: e.get("bbox") for e in m["elements"]}
    out = {"was": len(now), "changed": changed, "left": len(ql._clashes(p.manifest)),
           "patches": p.patches, "warnings": cold["warnings"],
           "same": boxes(p.manifest) == boxes(cold["manifest"]),
           "kept": saved == (ax.xaxis.get_major_locator(), ax.xaxis.get_major_formatter()),
           "undo": boxes(r([])["manifest"]) == boxes(original)}
    print(json.dumps(jsonable(out)))
elif mode == "downscale":
    from tavotto.engine import quicklayout as ql
    fig = globals()[sys.argv[5]](); r = render_of(fig); sc = fig.axes[0].collections[0]
    def look(): return [[float(v) for v in sc.get_sizes()], [float(v) for v in sc.get_linewidths()]]
    p = ql.Panel(key="k", rel_id="s.py", base=[], box=[0, 0, 1, 1], render=r)
    ql._render(p, []); out = [look()]; ql._downscale(p, 150); out.append(look())
    r(p.patches); out.append(look()); size = [x for x in p.patches if x["prop"] == "size"]
    r([]); out.append(look()); print(json.dumps({"looks": out, "size": size}))
else:
    from tavotto.engine import quicklayout as ql
    ql.licensed = lambda: True
    exec(sys.argv[5])  # 定义 solver(payload)
    name = sys.argv[6]
    r = render_of(globals()[name]())
    base = json.loads(sys.argv[7]) if len(sys.argv) > 7 else []
    kw = {"page": {"w": 210, "h": 297, "margin": 0}, **(json.loads(sys.argv[8]) if len(sys.argv) > 8 else {})}
    p = ql.Panel(key="k", rel_id="s.py", base=base, box=[0, 0, 1, 1], render=r)
    try:
        kw = {"target": "single", "profile": {"widths_mm": {"single": 80.0}, "severity": {}}, **kw}
        out = ql.plan_figure(p, label_pt=8, fix_spec=False, solver=solver, **kw)
        cold = render_of(globals()[name]())(out["panels"][0]["patches"])
        hot = {e["gid"]: e.get("bbox") for e in p.manifest["elements"]}
        same = all(hot.get(e["gid"]) == e.get("bbox") for e in cold["manifest"]["elements"])
        print(json.dumps(jsonable({"ok": True, "out": out, "replay_same": same, "warnings": cold["warnings"], "manifest": p.manifest})))
    except ql.QuickLayoutError as e:
        print(json.dumps({"ok": False, "code": e.code}))
"""

#: 最小假求解器：图幅、轴位置原样（宽度换成目标宽度时按比例），标签放在每个轴文字外沿的正上方
IDENTITY_SOLVER = r"""
def solver(payload):
    w, h = payload["figure"]["size_mm"]
    tw = payload["target"]["width_mm"]
    ops = [{"op": "figure.size", "ref": "f", "w": tw, "h": h}]
    for a in payload["axes"]:
        x, y, bw, bh = a["bbox"]
        ops.append({"op": "axes.position", "ref": "f", "element_ref": a["ref"], "x": x, "y": y, "w": bw, "h": bh})
        if payload["label"]["mode"] == "canvas":
            ops.append({"op": "label.place", "ref": "f", "x": a["ink"][0] * tw, "y": a["ink"][1] * h - 4.0})
    return {"ops": ops}
"""


def _run(*args: str) -> dict:
    proc = subprocess.run(
        [WORKER_PY, "-c", DRIVER, str(ENGINE_DIR), str(SRC), FIXTURES, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


@pytest.fixture(scope="module")
def manifests() -> dict:
    if WORKER_PY is None:
        pytest.skip("no worker python")
    return _run("manifests", "sample,twin,twin_only,inset,secondary,stray_labels,roomy")


# ---------------------------------------------------------------------------
# 认轴与跟着走的元素
# ---------------------------------------------------------------------------
@needs_worker
def test_sample_structure(manifests):
    a = quicklayoutfig.analyze(manifests["sample"])
    assert len(a.mains) == 6  # 三个示意图 + 两个频率图 + 最下面那块；色条不算
    assert sum(m.equal for m in a.mains) == 3
    (cb,) = a.colorbars
    assert len(cb.hosts) == 2 and cb.vertical  # 一根色条两个宿主（manifest 的 owner_gids）
    (sy,) = a.shared
    assert sy.side == "left" and len(sy.covers) == 2  # supylabel 管中间两个频率图
    assert a.label_mode == "move" and sorted(lab.letter for lab in a.labels) == [0, 1, 2, 3]
    # (a) 管上面三个示意图（同一组）
    top = sorted((m for m in a.mains if m.equal), key=lambda m: m.plot[0])
    assert len({a.group_of[m.gid] for m in top}) == 1
    assert not a.obstacles and not a.locked


@needs_worker
def test_b0_of_the_maintainer_example_fails_for_the_right_reasons(manifests):
    a = quicklayoutfig.analyze(manifests["sample"])
    metrics = {b["metric"] for b in quicklayoutfig.check(a, gap=1.5, padding=2.0)}
    # 最下面一块左轴线不齐、上下两个频率图的刻度文字压在一起、(c) 压着上面那块、x 轴标题出了图框
    assert {"align_left", "gap", "overlap", "edge"} <= metrics


@needs_worker
def test_twin_is_not_a_second_axes(manifests):
    a = quicklayoutfig.analyze(manifests["twin_only"])
    assert len(a.mains) == 1  # 一个轴 + twinx 不进图内排版
    b = quicklayoutfig.analyze(manifests["twin"])
    assert len(b.mains) == 2 and sum(len(m.twins) for m in b.mains) == 1
    assert quicklayout.figure_main_axes(manifests["twin_only"]) == 1


@needs_worker
def test_inset_and_locked_child_axes_follow_their_host(manifests):
    a = quicklayoutfig.analyze(manifests["inset"])
    assert len(a.mains) == 2
    s = quicklayoutfig.analyze(manifests["secondary"])
    assert len(s.mains) == 2 and not s.locked
    # 子轴的落位归父轴的 locator：不当 twin（不写它的 position）
    assert all(not m.twins for m in s.mains)


@needs_worker
def test_unreadable_labels_fall_back_to_canvas_labels_and_stay_put(manifests):
    # 维护者 2026-11-26 定：认不出就照 §二 在画布上加；疑似标签原地不动，图级的当障碍物（不当共享轴标题去挪）
    a = quicklayoutfig.analyze(manifests["stray_labels"])
    assert a.label_mode == "canvas" and not a.labels
    assert not a.shared
    assert {g for g, _r in a.obstacles} == {"fig.texts_0", "fig.texts_1"}


@needs_worker
def test_solver_input_carries_no_text(manifests):
    a = quicklayoutfig.analyze(manifests["sample"])
    refs = {m.gid: f"e{i}" for i, m in enumerate(a.mains)}
    blob = json.dumps(quicklayoutfig.solver_input(a, refs))
    for word in ("Frequency", "THz", "Amp", "Time", "(a)", "axes_"):
        assert word not in blob


def test_colorbar_keeps_its_mm_offset_and_thickness():
    m = quicklayoutfig.MainAxes(gid="h", plot=[10, 10, 50, 40], ink=[5, 10, 50, 45], equal=False)
    cb = quicklayoutfig.Colorbar(
        gid="c", rect=[52, 10, 54, 40], ink=[52, 10, 60, 40], hosts=["h"], vertical=True
    )
    a = quicklayoutfig.Analysis(
        size=(80, 60),
        mains=[m],
        colorbars=[cb],
        shared=[],
        labels=[],
        obstacles=[],
        label_mode="canvas",
    )
    axes, _ = quicklayoutfig.follow(a, {"h": [20, 5, 70, 55]})
    assert axes["c"] == [72, 5, 74, 55]


def _grid_with_shared_titles() -> quicklayoutfig.Analysis:
    """2×2 网格（mm，y 向下）+ 横跨全部四个轴的总标题与 supylabel。"""
    mains = []
    for gid, (x, y) in {"a": (12, 12), "b": (46, 12), "c": (12, 46), "d": (46, 46)}.items():
        mains.append(
            quicklayoutfig.MainAxes(
                gid=gid,
                plot=[x, y, x + 30, y + 26],
                ink=[x - 6, y - 1, x + 30, y + 31],
                equal=False,
            )
        )
    sup = quicklayoutfig.SharedText(
        gid="fig.texts_0", rect=[30, 2, 60, 6], anchor=(0.5, 0.02), covers=list("abcd"), side="top"
    )
    sy = quicklayoutfig.SharedText(
        gid="fig.texts_1", rect=[1, 25, 4, 60], anchor=(0.02, 0.5), covers=list("abcd"), side="left"
    )
    return quicklayoutfig.Analysis(
        size=(86, 80),
        mains=mains,
        colorbars=[],
        shared=[sup, sy],
        labels=[],
        obstacles=[],
        label_mode="canvas",
    )


def test_shared_titles_only_take_room_beside_the_outermost_row_and_column():
    # 总标题只算进最上面一行、supylabel 只算进最左一列：否则 2×2 的下一行也空出一条总标题的高度
    a = _grid_with_shared_titles()
    by = {m.gid: m for m in a.mains}
    for gid in "cd":
        assert quicklayoutfig.deco_ink(a, by[gid])[1] == by[gid].ink[1]
    for gid in "bd":
        assert quicklayoutfig.deco_ink(a, by[gid])[0] == by[gid].ink[0]
    assert quicklayoutfig.deco_ink(a, by["a"])[1] < by["a"].ink[1]
    assert quicklayoutfig.deco_ink(a, by["c"])[0] < by["c"].ink[0]


def test_the_suptitle_sits_above_the_label_band():
    # 居中的总标题横跨两列，与右边那列的子图标签同在一条带里就会压上：摞在标签带上面
    a = _grid_with_shared_titles()
    by = {m.gid: m for m in a.mains}
    band = 4.0
    top = quicklayoutfig.deco_ink(a, by["a"], band)[1]
    assert top <= by["a"].ink[1] - band - quicklayoutfig.SHARED_PAD_MM - 4.0 + 1e-9
    new_plot = {m.gid: list(m.plot) for m in a.mains}
    _, texts = quicklayoutfig.follow(a, new_plot, band)
    r = dict(texts)["fig.texts_0"]
    assert r[3] <= min(m.ink[1] for m in a.mains) - band - quicklayoutfig.SHARED_PAD_MM + 1e-9
    assert abs(r[1] - top) < 1e-9  # 给求解器的外沿与跟着走的落位一致


def test_anchor_moves_with_the_box_not_onto_it():
    # 锚点在外框左上角右下方 (1, 2) mm：挪外框之后锚点照样在新框的 (1, 2) mm 处
    got = quicklayoutfig.anchor_for(
        [10, 10, 20, 14], (11 / 100, 12 / 50), (100, 50), [30, 5, 40, 9], (80, 40)
    )
    assert got == [round(31 / 80, 5), round(7 / 40, 5)]


# ---------------------------------------------------------------------------
# 操作闭集
# ---------------------------------------------------------------------------
MAINS = {"e1": "axes_0", "e2": "axes_1"}
GOOD = [
    {"op": "figure.size", "ref": "f", "w": 80, "h": 60},
    {
        "op": "axes.position",
        "ref": "f",
        "element_ref": "e1",
        "x": 0.1,
        "y": 0.1,
        "w": 0.3,
        "h": 0.5,
    },
    {
        "op": "axes.position",
        "ref": "f",
        "element_ref": "e2",
        "x": 0.6,
        "y": 0.1,
        "w": 0.3,
        "h": 0.5,
    },
]


def test_figure_ops_accept_a_complete_plan():
    out = quicklayout._figure_ops(GOOD, MAINS, {"l1": "fig.texts_0"})
    assert out["size"] == (80.0, 60.0) and set(out["pos"]) == {"axes_0", "axes_1"}


@pytest.mark.parametrize(
    "extra",
    [
        {
            "op": "panel.place",
            "ref": "f",
            "x": 0,
            "y": 0,
            "w": 1,
            "h": 1,
        },  # 多图的操作不在图内闭集里
        {"op": "text.place", "ref": "f", "element_ref": "e1", "x": 1, "y": 1},  # 只许挪认出来的标签
        {
            "op": "axes.position",
            "ref": "p1",
            "element_ref": "e1",
            "x": 0,
            "y": 0,
            "w": 0.1,
            "h": 0.1,
        },
        {
            "op": "axes.position",
            "ref": "f",
            "element_ref": "e9",
            "x": 0,
            "y": 0,
            "w": 0.1,
            "h": 0.1,
        },
        {
            "op": "axes.position",
            "ref": "f",
            "element_ref": "e1",
            "x": 0.9,
            "y": 0,
            "w": 0.5,
            "h": 0.1,
        },
        {"op": "figure.size", "ref": "f", "w": float("nan"), "h": 10},
    ],
)
def test_any_bad_op_voids_the_whole_plan(extra):
    with pytest.raises(quicklayout.QuickLayoutError) as exc:
        quicklayout._figure_ops([*GOOD, extra], MAINS, {"l1": "fig.texts_0"})
    assert exc.value.code == "invalid_plan"


def test_a_plan_missing_an_axes_is_void():
    with pytest.raises(quicklayout.QuickLayoutError):
        quicklayout._figure_ops(GOOD[:2], MAINS, {})


# ---------------------------------------------------------------------------
# 旧组件 / 不可用
# ---------------------------------------------------------------------------
def test_old_component_is_told_apart_from_unavailable(monkeypatch):
    def old(cmd, payload, *, feature):
        raise prohost.ProUnavailable("unsupported", cmd)

    monkeypatch.setattr(prohost, "call", old)
    with pytest.raises(quicklayout.QuickLayoutError) as exc:
        quicklayout._ask_figure(None, {})
    assert exc.value.code == "pro_outdated"

    def gone(cmd, payload, *, feature):
        raise prohost.ProUnavailable("unsupported", feature)  # 组件不提供这个功能：不是「太旧」

    monkeypatch.setattr(prohost, "call", gone)
    with pytest.raises(quicklayout.QuickLayoutError) as exc:
        quicklayout._ask_figure(None, {})
    assert exc.value.code == "unavailable"


def test_plan_figure_refuses_without_license(monkeypatch):
    monkeypatch.setattr(quicklayout, "licensed", lambda: False)
    p = quicklayout.Panel(key="k", rel_id="s.py", base=[], box=[0, 0, 1, 1], render=lambda _p: {})
    with pytest.raises(quicklayout.QuickLayoutError) as exc:
        quicklayout.plan_figure(
            p, page={"w": 210, "h": 297}, target="single", profile={}, label_pt=8
        )
    assert exc.value.code == "not_licensed"


# ---------------------------------------------------------------------------
# 端到端（worker 解释器里整段跑事务，假求解器）
# ---------------------------------------------------------------------------
@needs_worker
def test_end_to_end_lands_existing_keys_and_replays_identically():
    got = _run("plan", IDENTITY_SOLVER, "roomy")
    assert got["ok"], got
    out = got["out"]
    assert out["mode"] == "figure" and out["grid"] is None
    assert out["notes"][0]["code"] == "in_figure"
    assert len(out["labels"]) == 2  # 图里没有标签：在画布上加
    assert not any("index" in x for x in out["labels"])
    props = {p["prop"] for p in out["panels"][0]["patches"]}
    assert props <= {"size_mm", "position"}  # 落成的全是现有键
    assert out["page"]["w"] == pytest.approx(80.0)
    assert got["replay_same"] and not got["warnings"]  # 热态 == 全量重放


@needs_worker
def test_3d_and_flat_axes_can_be_arranged_without_changing_the_view():
    got = _run("plan", IDENTITY_SOLVER, "projected_pair")
    assert got["ok"], got
    assert got["replay_same"] and not got["warnings"]
    out = got["out"]
    assert len(out["labels"]) == 2
    patches = out["panels"][0]["patches"]
    assert {x["prop"] for x in patches} == {"size_mm", "position"}
    assert {x["gid"] for x in patches if x["prop"] == "position"} == {"axes_0", "axes_1"}
    m = got["manifest"]
    assert quicklayout.figure_main_axes(m) == 2
    assert [v.equal for v in quicklayoutfig.analyze(m).mains] == [True, False]
    axis = next(e for e in m["elements"] if e["role"] == "axes3d")
    values = {f["prop"]: f.get("value") for f in axis["editable"]}
    assert (values["elev"], values["azim"]) == (22, 38)


@needs_worker
def test_single_axes_figure_needs_a_component_that_accepts_it():
    got = _run("plan", "def solver(_): raise AssertionError()", "twin_only")
    assert got == {"ok": False, "code": "too_few"}


@needs_worker
def test_single_axes_preserves_twin_and_never_adds_a_panel_letter():
    solver = IDENTITY_SOLVER.replace(
        "    w, h = payload",
        '    assert payload["arrange"]["solo"] and payload["label"]["mode"] == "none"\n'
        '    assert len(payload["axes"]) == 1\n'
        "    w, h = payload",
    ).replace('x, y, bw, bh = a["bbox"]', "x, y, bw, bh = 0.2, 0.15, 0.6, 0.65")
    got = _run(
        "plan",
        solver,
        "twin_only",
        "[]",
        json.dumps({"pro_caps": ["layout_solo"], "target": "auto"}),
    )
    assert got["ok"] and got["replay_same"] and not got["warnings"], got
    out = got["out"]
    assert out["mode"] == "figure" and not out["labels"] and not out["notes"]
    positions = [p for p in out["panels"][0]["patches"] if p["prop"] == "position"]
    assert len(positions) == 2 and positions[0]["value"] == positions[1]["value"]


@needs_worker
def test_single_axes_rejects_an_unrequested_label():
    solver = IDENTITY_SOLVER.replace('if payload["label"]["mode"] == "canvas":', "if True:")
    got = _run("plan", solver, "twin_only", "[]", json.dumps({"pro_caps": ["layout_solo"]}))
    assert got == {"ok": False, "code": "invalid_plan"}


@needs_worker
def test_solo_checks_real_capabilities_only_for_licensed_figures(manifests, monkeypatch):
    seen = []
    monkeypatch.setattr(prohost, "caps", lambda feature: seen.append(feature) or frozenset())
    monkeypatch.setattr(
        prohost, "call", lambda *a, **k: pytest.fail("no request to an older component")
    )
    for entitled, expected in [(False, "not_licensed"), (True, "too_few")]:
        monkeypatch.setattr(quicklayout, "licensed", lambda: entitled)
        with pytest.raises(quicklayout.QuickLayoutError) as exc:
            quicklayout.plan_figure(
                _static_panel(manifests["twin_only"]),
                page={"w": 210, "h": 297},
                target="auto",
                profile={},
                label_pt=8,
            )
        assert exc.value.code == expected
    assert seen == ["quick-layout"]


@needs_worker
def test_failed_checks_void_the_plan():
    # 假求解器原样摆回去：实例图的 B0 毛病一个都没修，验收不过 → 整份作废，不回方案
    got = _run("plan", IDENTITY_SOLVER, "sample")
    assert got["ok"] is False and got["code"] in ("not_converged", "figure_obstacle")


@needs_worker
def test_unreadable_axes_labels_get_canvas_labels_without_moving_or_overlapping():
    got = _run("plan", IDENTITY_SOLVER, "roomy_stray_axes")
    assert got["ok"], got
    out = got["out"]
    assert len(out["labels"]) == 2  # 画布上加了 (a)(b)
    patches = out["panels"][0]["patches"]
    assert not any(p["prop"] == "pos_frac" for p in patches)  # 脚本画的「A」「C」一个都没挪
    # 新加的画布标签不压脚本的字（与验收同一口径：8 pt 标签框）
    w, h = out["panels"][0]["box"][2:]
    lw, lh = 8 * quicklayout.PT_MM * 0.6 * 3, 8 * quicklayout.PT_MM * 1.2
    texts = [e for e in got["manifest"]["elements"] if e["gid"].endswith(".texts_0")]
    assert len(texts) == 2
    for lab in out["labels"]:
        r = [lab["x"], lab["y"], lab["x"] + lw, lab["y"] + lh]
        for e in texts:
            x, y, bw, bh = e["bbox"]
            t = [x * w, y * h, (x + bw) * w, (y + bh) * h]
            assert not (r[0] < t[2] and t[0] < r[2] and r[1] < t[3] and t[1] < r[3])


@needs_worker
def test_canvas_label_landing_on_a_suspected_label_voids_the_plan():
    got = _run("plan", IDENTITY_SOLVER, "roomy_stray_fig")
    assert got == {"ok": False, "code": "figure_obstacle"}


# ---------------------------------------------------------------------------
# 障碍物：发给求解器、让它绕开（维护者 2026-11-26 定）
# ---------------------------------------------------------------------------
def _static_panel(manifest: dict) -> quicklayout.Panel:
    return quicklayout.Panel(
        key="k",
        rel_id="s.py",
        base=[],
        box=[0, 0, 1, 1],
        render=lambda _p: {"manifest": manifest, "warnings": []},
    )


@needs_worker
def test_obstacles_go_to_the_solver_as_boxes_only(manifests, monkeypatch):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    seen: list[dict] = []

    def solver(payload):
        seen.append(payload)
        return {"ops": [], "error": "page_too_small"}

    with pytest.raises(quicklayout.QuickLayoutError):
        quicklayout.plan_figure(
            _static_panel(manifests["stray_labels"]),
            page={"w": 210, "h": 297},
            target="single",
            profile={"widths_mm": {"single": 80.0}},
            label_pt=8,
            fix_spec=False,
            solver=solver,
        )
    obs = seen[0]["obstacles"]
    assert len(obs) == 2 and all(set(o) == {"ref", "bbox"} and len(o["bbox"]) == 4 for o in obs)
    assert "(a)" not in json.dumps(seen[0]) and "fig.texts" not in json.dumps(seen[0])


@needs_worker
def test_solver_saying_it_cannot_fit_is_figure_obstacle(manifests, monkeypatch):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    with pytest.raises(quicklayout.QuickLayoutError) as exc:
        quicklayout.plan_figure(
            _static_panel(manifests["stray_labels"]),
            page={"w": 210, "h": 297},
            target="single",
            profile={"widths_mm": {"single": 80.0}},
            label_pt=8,
            fix_spec=False,
            solver=lambda _p: {"ops": [], "error": "figure_obstacle"},
        )
    assert exc.value.code == "figure_obstacle"


@needs_worker
def test_varied_label_offsets_relax_only_that_metric(manifests):
    a = quicklayoutfig.analyze(manifests["sample"])
    strict = {b["metric"] for b in quicklayoutfig.check(a, gap=1.5, padding=2.0)}
    loose = {
        b["metric"] for b in quicklayoutfig.check(a, gap=1.5, padding=2.0, uniform_labels=False)
    }
    assert "label_offset" in strict and strict - loose == {"label_offset"}


def test_obstacles_are_not_held_to_the_page_margin_but_still_block():
    m = quicklayoutfig.MainAxes(gid="h", plot=[10, 10, 50, 40], ink=[5, 5, 55, 45], equal=False)
    a = quicklayoutfig.Analysis(
        size=(80, 60),
        mains=[m],
        colorbars=[],
        shared=[],
        labels=[],
        obstacles=[("fig.texts_0", [0.5, 0.5, 3, 3])],
        label_mode="canvas",
    )
    metrics = {b["metric"] for b in quicklayoutfig.check(a, gap=1.5, padding=2.0)}
    assert "edge" not in metrics  # 脚本原样贴边的字不归我们管
    hit = quicklayoutfig.check(a, gap=1.5, padding=2.0, canvas_labels=[[1, 1, 4, 4]])
    assert any(b["metric"] == "obstacle" for b in hit)  # 新加的标签压上去照样作废


# ---------------------------------------------------------------------------
# #2266 Codex 首轮三条 P1
# ---------------------------------------------------------------------------
#: 把两个轴左右对调的假求解器：宿主挪了位置，拖过的 inset 不跟着走就会留在原地压到另一个轴
SWAP_SOLVER = r"""
def solver(payload):
    w, h = payload["figure"]["size_mm"]
    tw = payload["target"]["width_mm"]
    axes = sorted(payload["axes"], key=lambda a: a["bbox"][0])
    ops = [{"op": "figure.size", "ref": "f", "w": tw, "h": h}]
    for a, b in zip(axes, axes[::-1]):
        x, y, bw, bh = b["bbox"]
        ops.append({"op": "axes.position", "ref": "f", "element_ref": a["ref"], "x": x, "y": y, "w": a["bbox"][2], "h": bh})
    for a in axes:
        ops.append({"op": "label.place", "ref": "f", "x": a["ink"][0] * tw, "y": a["ink"][1] * h - 4.0})
    return {"ops": ops}
"""

#: 保持画布 80 × 40，求解器却回 80 × 80 的图
TALL_SOLVER = IDENTITY_SOLVER.replace(
    'ops = [{"op": "figure.size", "ref": "f", "w": tw, "h": h}]',
    'ops = [{"op": "figure.size", "ref": "f", "w": tw, "h": 80.0}]',
)


@needs_worker
def test_a_dragged_inset_follows_its_host():
    dragged = [{"gid": "axes_2", "prop": "position", "value": [0.3, 0.45, 0.12, 0.2]}]
    got = _run("plan", SWAP_SOLVER, "roomy_inset", json.dumps(dragged))
    assert got["ok"], got
    els = {e["gid"]: e for e in got["manifest"]["elements"]}
    inset, host = els["axes_2"]["bbox"], els["axes_0"]["bbox"]
    # 宿主挪到了右边，inset 还在宿主的绘图区里（同一仿射跟过去）
    assert host[0] > 0.5
    assert host[0] <= inset[0] and inset[0] + inset[2] <= host[0] + host[2] + 1e-6
    assert any(
        p["gid"] == "axes_2" and p["prop"] == "position" for p in got["out"]["panels"][0]["patches"]
    )


@needs_worker
def test_keep_canvas_refuses_a_figure_taller_than_the_page():
    got = _run(
        "plan",
        TALL_SOLVER,
        "roomy",
        "[]",
        json.dumps({"page": {"w": 80, "h": 40, "margin": 0}, "canvas": "keep"}),
    )
    assert got == {"ok": False, "code": "page_too_small"}


@needs_worker
def test_figure_never_covers_a_fixed_box():
    kw = {"fixed": [{"key": "img", "box": [0, 0, 30, 20]}], "outer_gap_mm": 3}
    got = _run("plan", IDENTITY_SOLVER, "roomy", "[]", json.dumps(kw))
    assert got["ok"], got
    x, y, w, h = got["out"]["panels"][0]["box"]
    assert y >= 23 - 1e-6  # 放到固定盒子下方、空一个图间距
    assert got["out"]["page"]["h"] >= y + h - 1e-6
    assert all(lab["y"] >= y for lab in got["out"]["labels"])  # 画布标签跟着图一起下移


# ---------------------------------------------------------------------------
# 大图幅先等比缩小；排完不许比原图多出重叠（ADR 0199 2026-12-25 修订）
# ---------------------------------------------------------------------------
@needs_worker
def test_an_oversized_figure_shrinks_text_lines_and_padding_together():
    keep = {"canvas": "keep", "page": {"w": 110, "h": 297, "margin": 0}}
    r = _run("plan", IDENTITY_SOLVER, "oversize", "[]", json.dumps(keep))
    assert r["ok"], r
    got = {(p["gid"], p["prop"]): p["value"] for p in r["out"]["panels"][0]["patches"]}
    assert got["axes_0.ylabel", "fontsize"] < 12 and got["axes_0.yticks", "fontsize"] >= 6
    assert got["axes_0.ylabel", "labelpad"] < 8
    assert got["axes_0", "spine_left_linewidth"] < 0.8
    assert r["out"]["spec_changes"] == []  # 等比缩小不是「按规范改了字号」
    assert r["replay_same"] and not r["warnings"]
    # 只放图例的那一格不是子图：两个子图、两个序号
    assert len(r["out"]["labels"]) == 2


@needs_worker
def test_a_normal_figure_keeps_its_own_font_sizes():
    r = _run("plan", IDENTITY_SOLVER, "roomy")
    if r["ok"]:
        assert not [p for p in r["out"]["panels"][0]["patches"] if p["prop"] == "fontsize"]


#: 没选期刊（规范不写栏宽）、也没选过宽度
AUTO = {"target": "auto", "profile": {"widths_mm": {}, "severity": {}}}
#: 比 100 mm 窄就说放不下
NARROW_REFUSED = IDENTITY_SOLVER.replace(
    "    ops = [", '    if tw < 100:\n        return {"error": "page_too_small"}\n    ops = [', 1
)


@needs_worker
@pytest.mark.parametrize(
    ("fixture", "solver", "kw", "width"),
    [
        ("roomy", IDENTITY_SOLVER, AUTO, None),  # 保持原宽
        ("roomy", NARROW_REFUSED, AUTO, 150.0),  # 原宽排不下：退回双栏
        ("oversize", IDENTITY_SOLVER, AUTO, 150.0),  # 大图幅照旧缩到双栏
        ("roomy", IDENTITY_SOLVER, {**AUTO, "target": "double"}, 150.0),  # 自己选了双栏
        ("roomy", IDENTITY_SOLVER, {**AUTO, "profile": {"widths_mm": {"double": 120.0}, "severity": {}}}, 120.0),
    ],
    ids=["keep", "too-narrow", "oversize", "chose-double", "journal"],
)  # fmt: skip
def test_width_is_kept_only_when_nobody_chose_one(manifests, fixture, solver, kw, width):
    r = _run("plan", solver, fixture, "[]", json.dumps(kw))
    assert r["ok"], r
    want = width or manifests["roomy"]["size_mm"][0]
    size = {p["prop"]: p["value"] for p in r["out"]["panels"][0]["patches"]}["size_mm"]
    assert size[0] == pytest.approx(want, abs=0.05)


@needs_worker
def test_a_kept_width_over_the_journal_height_cap_is_reported(manifests):
    """规范只写了最大图高、没写栏宽：照样保持原宽，不为压低图高把图改窄；超高由「图高超过上限」提示。"""
    w, h = manifests["roomy"]["size_mm"]
    profile = {"widths_mm": {}, "severity": {}, "max_height_mm": round(h * 0.7, 1)}
    r = _run("plan", IDENTITY_SOLVER, "roomy", "[]", json.dumps({**AUTO, "profile": profile}))
    assert r["ok"], r
    page = r["out"]["page"]
    assert page["w"] == pytest.approx(w, abs=0.05)
    found = preflight.run({"page": {"w_mm": page["w"], "h_mm": page["h"]}}, profile)
    assert any(x["id"] == "page-height" for x in found)


@needs_worker
def test_unchanged_is_reported_only_when_nothing_visibly_moved():
    assert (
        _run("plan", IDENTITY_SOLVER, "roomy", "[]", json.dumps(AUTO))["out"]["unchanged"] is True
    )
    # 图幅换了、绘图区挪了 1 mm 左右都算有变化
    wider = json.dumps({**AUTO, "target": "double"})
    assert _run("plan", IDENTITY_SOLVER, "roomy", "[]", wider)["out"]["unchanged"] is False
    nudged = IDENTITY_SOLVER.replace('"y": y, "w": bw', '"y": y + 1.0 / h, "w": bw')
    assert _run("plan", nudged, "roomy", "[]", json.dumps(AUTO))["out"]["unchanged"] is False


#: 把轴排得极扁：原来不重叠的刻度文字会压到一起
SQUASH_SOLVER = IDENTITY_SOLVER.replace('"h": bh})', '"h": bh * 0.03})')


@needs_worker
def test_a_layout_that_creates_new_overlaps_is_refused():
    r = _run("plan", SQUASH_SOLVER, "roomy")
    assert r == {"ok": False, "code": "not_converged"}


# ---------------------------------------------------------------------------
# 两张以上、每张本身又是多子图（ADR 0199 2026-12-25 修订）
# ---------------------------------------------------------------------------
#: 外层竖着摞、轴不动；图内原样摆回去并回执认得 `frame_mm`
NESTED = (
    IDENTITY_SOLVER.replace("def solver", "def inner").replace(
        'return {"ops": ops}', 'return {"ops": ops, "frame": True}'
    )
    + r"""
def outer(payload):
    ops = []
    for i, p in enumerate(payload["panels"]):
        y = 1.5 + 53 * i
        ops += [{"op": "panel.place", "ref": p["ref"], "x": 1.5, "y": y, "w": 77, "h": 50},
                {"op": "figure.size", "ref": p["ref"], "w": 77, "h": 50},
                {"op": "label.place", "ref": p["ref"], "x": 2.0, "y": y + 0.5}]
    cells = {p["ref"]: [i, 0] for i, p in enumerate(payload["panels"])}
    return {"ops": ops, "grid": {"rows": 2, "cols": 1, "cells": cells, "col_ratios": [1.0], "row_ratios": [0.5, 0.5]}}
"""
)
SQUASH = '"h": bh})', '"h": bh * 0.03})'


@needs_worker
def test_each_composed_figure_is_tidied_inside_its_own_frame():
    r = _run("multi", NESTED, "roomy,roomy", "inner")
    assert r["ok"] is True
    first = r["seen"][0]
    assert first["target"]["width_mm"] == 77 and first["arrange"]["page_h"] == 50
    assert first["label"]["mode"] == "none"  # 外层已经给这张图留了一个标签
    # 绘图区整体的四边：左 0.16、上 1-0.75、右 1-0.94、下 0.2
    assert first["target"]["frame_mm"] == pytest.approx([12.32, 12.5, 4.62, 10.0], abs=0.01)
    assert [p["box"] for p in r["out"]["panels"]] == [[1.5, 1.5, 77, 50], [1.5, 54.5, 77, 50]]
    assert all(any(x["prop"] == "position" for x in p["patches"]) for p in r["out"]["panels"])


@needs_worker
@pytest.mark.parametrize(
    "inner",
    [
        NESTED.replace(', "frame": True', ""),  # 旧组件不认 `frame_mm`，没有回执
        NESTED.replace(*SQUASH),  # 图内排出了新的重叠
    ],
    ids=["old-component", "new-overlap"],
)
def test_a_figure_that_cannot_be_tidied_keeps_the_outer_result(inner):
    r = _run("multi", inner, "roomy,roomy", "inner")
    assert r["ok"] is True and r["seen"]
    assert r["out"] == _run("multi", inner, "roomy,roomy", "off")["out"]


@needs_worker
def test_figures_that_draw_their_own_letters_get_no_second_label():
    r = _run("multi", NESTED, "roomy_labelled,roomy", "inner")
    assert r["ok"] is True
    assert [x["key"] for x in r["out"]["labels"]] == ["k1"]


@needs_worker
def test_new_overlaps_from_the_outer_layout_are_refused():
    squash = NESTED.replace(
        '"x": 2.0, "y": y + 0.5}]',
        '"x": 2.0, "y": y + 0.5}]\n        if payload["round"] > 1:\n            ops += [{"op": "axes.position", "ref": p["ref"], "element_ref": a["ref"], "x": a["bbox"][0], "y": 0.4, "w": a["bbox"][2], "h": 0.016} for a in p["elements"] if a["role"] == "axes" and a["main"]]',
    )
    r = _run("multi", squash, "roomy,roomy", "off")
    assert r == {"ok": False, "code": "not_converged", "refs": ["k0", "k1"]}


def test_pinned_labels_follow_their_axes_when_the_outer_layout_moves_them(monkeypatch):
    """上一次排版把 (a) 定在了图上的绝对位置：外层再挪轴，标签要保持与轴的 mm 距离；没定过的不写。"""
    mains = [
        quicklayoutfig.MainAxes(gid=f"axes_{i}", plot=r, ink=r, equal=False)
        for i, r in enumerate(([20, 20, 45, 60], [70, 20, 95, 60]))
    ]
    labels = [
        quicklayoutfig.Label(gid=f"axes_{i}.texts_0", rect=[x, 10, x + 3, 14], anchor=(x / 100, 0.14), letter=i, group=f"axes_{i}")
        for i, x in enumerate((10, 60))
    ]  # fmt: skip
    a = quicklayoutfig.Analysis(
        size=(100.0, 80.0), mains=mains, colorbars=[], shared=[], labels=labels, obstacles=[],
        label_mode="move", group_of={m.gid: m.gid for m in mains},
    )  # fmt: skip
    monkeypatch.setattr(quicklayoutfig, "analyze", lambda _m: a)
    p = quicklayout.Panel(key="k", rel_id="s.py", base=[], box=[0, 0, 100, 80], render=None)
    p.patches = [{"gid": "axes_0.texts_0", "prop": "pos_frac", "value": [0.1, 0.14]}]
    # 图幅 100×80 → 100×100；axes_0 的绘图区左上角 (20, 20) → (24, 30)
    quicklayout._carry_texts(p, [100, 100], {"axes_0": [0.24, 0.3, 0.25, 0.4]})
    got = {(x["gid"], x["prop"]): x["value"] for x in p.patches}
    assert list(got) == [("axes_0.texts_0", "pos_frac")]
    assert got["axes_0.texts_0", "pos_frac"] == pytest.approx([0.14, 0.212])  # 锚点同移 (4, 10) mm


def _cand(letter, x):
    return (
        {"gid": f"fig.texts_{letter}", "anchor": [x / 100, 0.9]},
        ord(letter) - 97,
        [x, 10, x + 3, 14],
    )


@pytest.mark.parametrize(
    ("letters", "known"), [("ab", True), ("cd", True), ("ac", False), ("xy", False), ("uv", False)]
)
def test_letters_need_not_start_at_a_but_must_be_consecutive(letters, known):
    """整页连续编号之后，一张图里可能是 (c)(d)：再点一次要照样认得。x y、u v 多半是变量名，不认。"""
    plots = {"axes_0": [20, 20, 45, 60], "axes_1": [70, 20, 95, 60]}
    got = quicklayoutfig._assign_labels([_cand(c, x) for c, x in zip(letters, (10, 60))], plots)
    assert [chr(97 + lab.letter) for lab in got] == (list(letters) if known else [])


def _numbered(monkeypatch, figures, outside, boxes=None, used=None):
    """`figures`：{图: 自带的序号原文列表}；没有自带序号的给空列表。返回（每张图的第一个字母, 改写后的文字）。"""

    def analyze(m):
        labels = [
            quicklayoutfig.Label(
                gid=f"t{i}",
                rect=[0, 0, 1, 1],
                anchor=(0, 0),
                letter=ord(t.strip("()").lower()) - 97,
                group=str(i),
            )
            for i, t in enumerate(m["texts"])
        ]
        return quicklayoutfig.Analysis(
            (60, 40), [0, 1], [], [], labels, [], "move" if labels else "canvas"
        )

    monkeypatch.setattr(quicklayoutfig, "analyze", analyze)
    monkeypatch.setattr(quicklayout, "_render", lambda _p, _patches: None)
    panels = []
    for i, (key, texts) in enumerate(figures.items()):
        p = quicklayout.Panel(key=key, rel_id=key, base=[], box=(boxes or {}).get(key, [0, i * 50, 10, 10]), render=None)  # fmt: skip
        p.manifest = {
            "texts": texts,
            "elements": [
                {"gid": f"t{j}", "editable": [{"prop": "text", "value": t}]}
                for j, t in enumerate(texts)
            ],
        }
        panels.append(p)
    first = quicklayout._number_page(panels, [{"key": k} for k in outside], None, used)
    return first, {p.key: [x["value"] for x in p.patches] for p in panels}


def test_the_page_is_numbered_in_reading_order_keeping_each_writing(monkeypatch):
    first, texts = _numbered(
        monkeypatch, {"p": [], "q": ["(a)", "(b)"], "r": [], "s": ["A", "B"]}, ["p", "r"]
    )
    assert first == {"p": 0, "q": 1, "r": 3, "s": 4}
    assert texts == {"p": [], "q": ["(b)", "(c)"], "r": [], "s": ["E", "F"]}
    # 阅读顺序按摆放，不按传进来的顺序；本来就对的不写覆盖
    first, texts = _numbered(
        monkeypatch, {"p": [], "q": ["a", "b"]}, ["p"], {"p": [0, 50, 9, 9], "q": [0, 0, 9, 9]}
    )
    assert first == {"q": 0, "p": 2} and texts == {"p": [], "q": []}


def test_letters_used_by_figures_left_alone_are_skipped(monkeypatch):
    """锁定 / 没选中的图已占的字母跳过（维护者 2026-12-26 定）。自带序号的图要一段连着的，否则下次认不出。"""
    first, texts = _numbered(
        monkeypatch, {"p": [], "q": ["(a)", "(b)"], "r": []}, ["p", "r"], used={0, 2}
    )
    assert first == {"p": 1, "q": 3, "r": 5}
    assert texts["q"] == ["(d)", "(e)"]
    # 一张自带序号的都没有也要跳
    first, _ = _numbered(monkeypatch, {"p": [], "r": []}, ["p", "r"], used={0, 1})
    assert first == {"p": 2, "r": 3}
    # 跳过之后超出上限：什么都不改
    full = set(range(quicklayoutfig.MAX_LETTERS - 1))
    first, texts = _numbered(monkeypatch, {"p": [], "q": ["a", "b"]}, ["p"], used=full)
    assert first == {} and texts["q"] == []


def test_figures_on_one_row_are_numbered_left_to_right_despite_a_hair_of_offset(monkeypatch):
    """求解器没给网格时按位置排：同一行差 0.01 mm 不算上下两行，不然序号左右颠倒。"""
    first, _ = _numbered(
        monkeypatch,
        {"right": [], "left": ["a", "b"], "below": []},
        ["right", "below"],
        {"left": [0, 10.01, 9, 9], "right": [50, 10, 9, 9], "below": [0, 40, 9, 9]},
    )
    assert first == {"left": 0, "right": 2, "below": 3}


@pytest.mark.parametrize(
    ("rect", "inside"), [([1, 1, 4, 4], True), ([-0.3, 1, 4, 4], False), ([57, 1, 60.4, 4], False)]
)
def test_letters_sticking_out_of_the_figure_are_noticed(monkeypatch, rect, inside):
    lab = quicklayoutfig.Label(gid="t", rect=rect, anchor=(0, 0), letter=0, group="axes_0")
    fake = quicklayoutfig.Analysis((60, 40), [], [], [], [lab], [], "move")
    monkeypatch.setattr(quicklayoutfig, "analyze", lambda _m: fake)
    assert quicklayout._letters_inside({}) is inside


def test_numbering_is_left_alone_without_own_letters_or_with_too_many(monkeypatch):
    assert _numbered(monkeypatch, {"p": [], "q": []}, ["p", "q"]) == ({}, {"p": [], "q": []})
    many = {f"p{i}": ["(a)", "(b)", "(c)"] for i in range(7)}
    first, texts = _numbered(monkeypatch, many, [])
    assert first == {} and not any(texts.values())


def test_letters_written_on_the_figure_follow_their_axes_from_the_first_time(monkeypatch):
    """脚本用 `fig.text(…)` 写的 (a)(b)：位置是整张图的比例，图一缩小就露在图外、怎么也排不成。第一次排版就要跟着子图走；
    用 `ax.text` 写的 matplotlib 自己会带着走，不写多余的覆盖。"""
    mains = [
        quicklayoutfig.MainAxes(gid=f"axes_{i}", plot=r, ink=r, equal=False)
        for i, r in enumerate(([20, 20, 45, 60], [70, 20, 95, 60]))
    ]
    gids = ("fig.texts_0", "axes_1.texts_0")
    labels = [
        quicklayoutfig.Label(gid=g, rect=[x, 10, x + 3, 14], anchor=(x / 100, 0.14), letter=i, group=f"axes_{i}")
        for i, (g, x) in enumerate(zip(gids, (10, 60), strict=True))
    ]  # fmt: skip
    a = quicklayoutfig.Analysis(
        size=(100.0, 80.0), mains=mains, colorbars=[], shared=[], labels=labels, obstacles=[],
        label_mode="move", group_of={m.gid: m.gid for m in mains},
    )  # fmt: skip
    monkeypatch.setattr(quicklayoutfig, "analyze", lambda _m: a)
    p = quicklayout.Panel(key="k", rel_id="s.py", base=[], box=[0, 0, 100, 80], render=None)
    quicklayout._carry_texts(p, [100, 100], {"axes_0": [0.24, 0.3, 0.25, 0.4]})
    assert [(x["gid"], x["prop"]) for x in p.patches] == [("fig.texts_0", "pos_frac")]
    assert p.patches[0]["value"] == pytest.approx([0.14, 0.212])


@needs_worker
def test_shrinking_a_big_figure_keeps_bubble_areas_in_proportion():
    """气泡大小常常就是数据：整组同乘一个倍数，不许被汇总值抹平；重放不累乘，撤销回到原样。"""
    r = _run("downscale", "bubbles")
    before, shrunk, replayed, undone = r["looks"]
    ratio = [b / a for a, b in zip(before[0], shrunk[0])]
    assert ratio[0] < 0.5 and ratio == pytest.approx([ratio[0]] * 4)
    assert shrunk[1] == before[1]  # 逐点不同的描边不写汇总值
    assert replayed == shrunk and undone == before
    assert all(set(x["value"]) == {"scale"} for x in r["size"])


# ---------------------------------------------------------------------------
# 柱顶数字让开误差棒（ADR 0199 2026-12-26 修订）
# ---------------------------------------------------------------------------
def _offsets(r: dict) -> dict:
    return {p["gid"]: p["value"] for p in r["out"]["panels"][0]["patches"] if p["prop"] == "offset_pt"}  # fmt: skip


@needs_worker
def test_numbers_touching_an_error_bar_are_lifted_and_clear_ones_stay():
    r = _run("plan", IDENTITY_SOLVER, "bar_labels", "[]", json.dumps(AUTO))
    assert r["ok"], r
    off = _offsets(r)
    assert set(off) == {"axes_0.texts_0", "axes_0.texts_1"}  # 离得够远的、柱子里的、空白处的都不动
    assert all(dx == 0 and dy > 0 for dx, dy in off.values())
    assert r["out"]["unchanged"] is False and r["replay_same"] and not r["warnings"]
    els = {e["gid"]: e for e in r["manifest"]["elements"]}
    h = r["manifest"]["size_mm"][1]
    caps = [p["points"] for p in els["axes_0.errorbar_0"]["geometry"]["paths"]]
    for gid in off:
        x, y, w, bh = els[gid]["bbox"]
        near = min(q[1] for pts in caps for q in pts if x <= q[0] <= x + w)
        assert (near - y - bh) * h == pytest.approx(quicklayout.BAR_LABEL_GAP_MM, abs=0.06)
    # 再点一次：已经让开了，不会越抬越高
    again = _run("plan", IDENTITY_SOLVER, "bar_labels", json.dumps(r["out"]["panels"][0]["patches"]), json.dumps(AUTO))  # fmt: skip
    assert _offsets(again) == off and again["out"]["unchanged"] is True


@needs_worker
def test_numbers_are_lifted_when_several_figures_are_arranged():
    r = _run("multi", NESTED, "bar_labels,roomy", "off")
    assert r["ok"], r
    by = {p["key"]: [x for x in p["patches"] if x["prop"] == "offset_pt"] for p in r["out"]["panels"]}  # fmt: skip
    assert {x["gid"] for x in by["k0"]} == {"axes_0.texts_0", "axes_0.texts_1"} and not by["k1"]


@needs_worker
def test_a_number_the_user_dragged_is_left_alone():
    # 拖到的位置仍贴着误差棒（就是它原来的锚点）：那是用户自己选的，不许再抬
    at = _run("offset", "[[]]")[0]["anchor"]
    base = [{"gid": "axes_0.texts_0", "prop": "pos_frac", "value": at}]
    r = _run("plan", IDENTITY_SOLVER, "bar_labels", json.dumps(base), json.dumps(AUTO))
    assert r["ok"], r
    assert set(_offsets(r)) == {"axes_0.texts_1"}


@needs_worker
def test_a_lift_that_would_leave_the_axes_is_dropped():
    # 坐标轴上沿正好在数字头顶：抬上去就出框，保持原样
    base = [{"gid": "axes_0", "prop": "ylim", "value": [0, 64.0]}]
    r = _run("plan", IDENTITY_SOLVER, "bar_labels", json.dumps(base), json.dumps(AUTO))
    assert r["ok"], r
    assert not _offsets(r)


@needs_worker
def test_the_offset_follows_the_data_yields_to_a_drag_and_undoes_cleanly():
    gid = "axes_0.texts_0"
    off = {"gid": gid, "prop": "offset_pt", "value": [0, 7.2]}
    lim = {"gid": "axes_0", "prop": "ylim", "value": [0, 50]}
    drag = {"gid": gid, "prop": "pos_frac", "value": [0.3, 0.3]}
    seq = [[], [off], [off], [off, lim], [lim], [drag, off], [off, drag], []]
    plain, up, twice, both, scaled, d1, d2, undone = _run("offset", json.dumps(seq))
    rise = 7.2 / 72 * 25.4 / 50  # 图高 50 mm
    assert plain["anchor"][1] - up["anchor"][1] == pytest.approx(rise, abs=1e-4)
    assert up == twice and up["offset_pt"] == [0, 7.2]
    assert scaled["anchor"][1] - both["anchor"][1] == pytest.approx(rise, abs=1e-4)
    assert d1["anchor"] == pytest.approx([0.3, 0.3], abs=1e-4) and d1["bbox"] == d2["bbox"]
    assert undone == plain


@needs_worker
@pytest.mark.parametrize("side", ["top", "bottom", "old", "mixed"])
def test_corner_tick_spacing_moves_only_uniform_new_clashes(side):
    result = _run("corners", side)
    assert result["was"] == 1
    assert result["same"] and result["undo"] and result["kept"] and not result["warnings"]
    if side in {"old", "mixed"}:
        assert not result["changed"] and not result["patches"]
        return
    assert result["changed"] and not result["left"]
    (patch,) = result["patches"]
    assert (patch["gid"], patch["prop"]) == ("axes_0.xticks", "tick_label_pad")
    assert 2 < patch["value"] < 8


NUMBERED_FIGURE = r"""
def numbered():
    fig, axs = plt.subplots(1, 2, figsize=(6, 3.5))
    fig.subplots_adjust(left=.10, right=.92, bottom=.14, top=.78, wspace=.4)
    for ax, letter in zip(axs, 'ab'):
        ax.plot([0, 1], [.25, .75])
        ax.set(xlim=(0,1), ylim=(0,1), xticks=[], yticks=[])
        if kind == 'title':
            ax.set_title(f'({letter})  Data in band {letter}', loc='left', weight='bold')
        elif kind == 'prefix':
            ax.text(0, 1.04, f'({letter})  Band {letter}', transform=ax.transAxes)
        elif kind == 'point':
            ax.text(.1, .8, letter)
        elif kind == 'arrow':
            ax.annotate(letter, xy=(.1, .8), xytext=(0, 5), textcoords='offset points',
                        arrowprops=dict(arrowstyle='->'))
        elif kind == 'data':
            ax.annotate(letter, xy=(.1, .8))
        elif kind == 'corner':
            ax.annotate(letter, xy=(0, 1), xycoords='axes fraction',
                        xytext=(-6, 5), textcoords='offset points')
        elif kind == 'transform':
            ax.annotate(letter, xy=(0, 1), xycoords=ax.transAxes,
                        xytext=(-6, 5), textcoords='offset points')
        elif kind == 'figure_transform':
            ax.annotate(letter, xy=(ax.get_position().x0, .81), xycoords=fig.transFigure)
        elif kind == 'data_transform':
            ax.annotate(letter, xy=(.1, .8), xycoords=ax.transData)
        elif kind == 'blended':
            ax.text(.1, .8, letter, transform=ax.get_xaxis_transform())
        elif kind == 'control':
            ax.set_title(f'({letter})  Model {letter}', loc='left')
            ax.text(.25, .7, 'x' if letter == 'a' else 'y', transform=ax.transAxes)
    return fig
"""


@needs_worker
@pytest.mark.parametrize(
    "kind",
    [
        "title",
        "prefix",
        "point",
        "arrow",
        "data",
        "corner",
        "transform",
        "figure_transform",
        "data_transform",
        "blended",
        "control",
    ],
)
def test_script_titles_and_data_letters_have_different_layout_roles(kind):
    solver = IDENTITY_SOLVER + NUMBERED_FIGURE + f"\nkind = {kind!r}\n"
    options = {"target": "page", "page": {"w": 152.4, "h": 88.9}}
    got = _run("plan", solver, "numbered", "[]", json.dumps(options))
    assert got["ok"] and got["replay_same"] and not got["warnings"]
    out = got["out"]
    numbered = kind in ("title", "prefix", "corner", "transform", "figure_transform", "control")
    assert len(out["labels"]) == (0 if numbered else 2)
    assert quicklayout.own_letters(got["manifest"]) == ([0, 1] if numbered else [])
    assert not {p["prop"] for p in out["panels"][0]["patches"]} & {"text", "pos_frac"}


@needs_worker
def test_numbered_title_does_not_accept_extra_canvas_letters():
    solver = IDENTITY_SOLVER.replace('if payload["label"]["mode"] == "canvas":', "if True:")
    solver += NUMBERED_FIGURE + "\nkind = 'title'\n"
    options = {"target": "page", "page": {"w": 152.4, "h": 88.9}}
    got = _run("plan", solver, "numbered", "[]", json.dumps(options))
    assert got == {"ok": False, "code": "invalid_plan"}


CORNER_FIGURE = r"""
def corner():
    fig, ax = plt.subplots(figsize=(4, 3))
    fig.subplots_adjust(left=.25, bottom=.25, top=.85, right=.85)
    ax.set(xticks=[0, 1], yticks=[0, 1], xlim=(0, 1), ylim=(0, 1))
    ax.set_xticklabels(["0.00", "1.00"])
    ax.set_yticklabels(["0.00", "1.00"])
    ax.tick_params(axis="both", labelsize=13, pad=2, length=2)
    return fig
"""


@needs_worker
@pytest.mark.parametrize("manual,refuse", [(False, False), (True, False), (False, True)])
def test_solo_may_separate_an_existing_pair_but_keeps_a_valid_fallback(manual, refuse):
    solver = IDENTITY_SOLVER + CORNER_FIGURE
    if refuse:
        solver += """
first = solver
def solver(payload):
    if payload["round"] > 1:
        return {"error": "page_too_small"}
    return first(payload)
"""
    pad = {"gid": "axes_0.xticks", "prop": "tick_label_pad", "value": 2}
    base = [pad] if manual else []
    options = {"target": "page", "page": {"w": 101.6, "h": 76.2}, "pro_caps": ["layout_solo"]}
    result = _run("plan", solver, "corner", json.dumps(base), json.dumps(options))
    assert result["ok"] and result["replay_same"] and not result["warnings"]
    patches = result["out"]["panels"][0]["patches"]
    changes = [p for p in patches if p["prop"] == "tick_label_pad"]
    remaining = quicklayout._clashes(result["manifest"])
    if manual or refuse:
        assert changes == base and len(remaining) == 1
    else:
        assert len(changes) == 1 and 2 < changes[0]["value"] < 8
        assert not remaining


@needs_worker
def test_a_real_pair_can_move_inside_the_edge_without_rearranging_its_axes():
    result = _run("compact")
    assert result["before"][0] * 100 < quicklayout.EDGE_MIN_MM
    assert result["after"][0] * 100 == pytest.approx(quicklayout.FRAME_PAD_MM, abs=0.02)
    assert result["letters"] == [0, 1]
    assert result["same"] and result["replay"] and result["stable"]
    assert result["undo"] and result["redo"]
    assert not result["warnings"] and not result["fresh"]
    assert {(p["gid"], p["prop"]) for p in result["patches"]} == {
        ("axes_0", "position"),
        ("axes_1", "position"),
        ("fig.texts_0", "pos_frac"),
        ("fig.texts_1", "pos_frac"),
    }


@needs_worker
def test_only_plain_y_ticks_advertise_their_distance():
    pads = _run("pads")
    assert [pads[f"axes_{i}.yticks"] for i in range(6)] == [3.5, 3.5, 6, None, None, None]
    assert [pads[f"axes_{i}.xticks"] for i in range(6)] == [3.5] * 6


@needs_worker
def test_single_projection_fits_labels_in_the_frame_and_keeps_the_view():
    r = _run("projection")
    assert max(r["before"][2:]) > 1
    x0, y0, x1, y1 = r["after"]
    assert x0 > 0 and y0 * 50 >= 4 and max(x1, y1) < 1
    assert r["same"] and r["replay"] and r["stable"]
    assert not r["warnings"] and not r["fresh"]
    (patch,) = r["patches"]
    assert (patch["gid"], patch["prop"]) == ("axes_0", "position")


def test_projection_recovery_is_bounded_and_rejects_new_overlap(monkeypatch):
    m = {
        "size_mm": [100, 70],
        "elements": [
            {"gid": "figure", "role": "figure", "ink_bbox": [0.1, 0.1, 0.9, 0.9]},
            {"gid": "axes_0", "role": "axes3d", "bbox": [0.29, 0.2, 0.42, 0.6], "resizable": True},
        ],
    }
    seen = []

    def render(patches):
        seen.append(list(patches))
        return {"manifest": m}

    p = quicklayout.Panel(key="k", rel_id="q.py", base=[], box=[0, 0, 100, 70], render=render)
    quicklayout._render(p, [])
    seen.clear()
    monkeypatch.setattr(
        quicklayout,
        "_clashes",
        lambda _: {("text-overlap", ("axes_0.xticklabels_2", "axes_0.xticklabels_3")): 3},
    )
    quicklayout._fit_projection(p, {}, 4)
    assert 1 < len(seen) <= 4
    assert p.patches == seen[-1] == []
    quicklayout._fit_projection(p, {}, 4)
    assert len(seen) <= 4
    seen.clear()
    m["elements"][1]["resizable"] = False
    quicklayout._fit_projection(p, {}, 4)
    assert not seen


@needs_worker
def test_manual_axes_and_grid_keep_the_same_spans_when_both_images_shrink():
    # 左图跨两行却落在行缝，右上图跨两列却落在列缝。钉住实测框不能丢原来的分组。
    before = [["axes_2", "axes_3"]]
    assert _run("slots") == [[before, before, [], before]] * 2


@needs_worker
def test_gridspec_keeps_the_short_3d_projection_next_to_both_rows():
    manifest = _run("manifests", "projected_stacked")["projected_stacked"]
    a = quicklayoutfig.analyze(manifest)
    m, b, c, d = a.mains
    assert m.plot[1] > b.plot[3] and m.plot[3] < c.plot[1]
    assert quicklayoutfig.find_subrows(a.mains) == [[c.gid, d.gid]]
    refs = {m.gid: f"e{i}" for i, m in enumerate(a.mains)}
    payload = quicklayoutfig.solver_input(a, refs)
    assert payload[0]["row_peers"] == ["e1", "e2", "e3"]
    assert all("row_peers" not in ax for ax in payload[1:])
    # 用户把轴另拖到下方，原 GridSpec 不再支配它。
    for el in manifest["elements"]:
        if el["gid"] == m.gid:
            el["bbox"][1] = 0.92
    assert not quicklayoutfig.analyze(manifest).mains[0].row_peers


@needs_worker
@pytest.mark.parametrize(
    "loc,side",
    [
        ("center right", "right"),
        ("center left", "left"),
        ("upper center", "top"),
        ("lower center", "bottom"),
        ("center", None),
    ],
)
def test_only_a_named_unmoved_figure_legend_can_reserve_a_side(manifests, monkeypatch, loc, side):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    m = manifests["roomy"]
    legend = {
        "gid": "fig.legend_0",
        "role": "legend",
        "bbox": (
            [0.35, 0.01 if side == "top" else 0.91, 0.30, 0.08]
            if side in ("top", "bottom")
            else [0.81 if side == "right" else 0.01, 0.36, 0.18, 0.28]
        ),
        "editable": [{"prop": "loc", "value": loc}, {"prop": "loc_anchor", "value": None}],
    }
    manifest = dict(m, elements=[*m["elements"], legend])

    def obstacle():
        seen = []

        def solver(payload):
            seen.append(payload)
            return {"ops": [], "error": "page_too_small"}

        with pytest.raises(quicklayout.QuickLayoutError):
            quicklayout.plan_figure(
                _static_panel(manifest),
                page={"w": 100, "h": 100},
                target="page",
                profile={},
                label_pt=8,
                fix_spec=False,
                solver=solver,
            )
        return seen[0]["obstacles"][0]

    data = obstacle()
    assert data.get("side") == side
    assert set(data) <= {"ref", "bbox", "side"}
    legend["editable"][1]["value"] = [0.9, 0.5]
    assert "side" not in obstacle()


@needs_worker
@pytest.mark.parametrize(
    "next_step", ["ok", "edge", "shifted_edge", "gap", "page_too_small", "same", "twice"]
)
def test_tick_width_feedback_is_bounded_and_keeps_a_valid_layout(manifests, monkeypatch, next_step):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    original = manifests["roomy"]
    measured = json.loads(json.dumps(original))
    if next_step != "same":
        for e in measured["elements"]:
            if e["gid"].startswith("axes_0.yticklabels_"):
                e["bbox"][0] -= 0.018
    panel = _static_panel(original)
    calls = []
    draws = []

    def render(patches):
        draws.append(patches)
        # 放宽后自动刻度换档，新的文字外沿改变了第二轮的图间距或留白。
        if len(calls) == 2 and next_step in ("gap", "shifted_edge", "twice"):
            return {"manifest": original, "warnings": []}
        return {"manifest": measured if patches else original, "warnings": []}

    def solver(payload):
        calls.append(payload)
        if len(calls) == 2 and next_step == "page_too_small":
            return {"ops": [], "error": "page_too_small"}
        w, h = payload["figure"]["size_mm"]
        ops = [{"op": "figure.size", "ref": "f", "w": w, "h": h}]
        for ax in payload["axes"]:
            x, y, dx, dy = ax["bbox"]
            ops.append(
                dict(op="axes.position", ref="f", element_ref=ax["ref"], x=x, y=y, w=dx, h=dy)
            )
            short = len(calls) == 2 and next_step in ("edge", "shifted_edge")
            left = 0.1 if short else ax["ink"][0] * w
            ops.append(dict(op="label.place", ref="f", x=left, y=3))
        return {"ops": ops, "col_class": True, "label_grid": True}

    if next_step == "gap":
        real_check = quicklayoutfig.check

        def check(a, **kw):
            if len(calls) == 2:
                return [{"metric": "gap", "delta_mm": -1.0}]
            return real_check(a, **kw)

        monkeypatch.setattr(quicklayoutfig, "check", check)
    panel.render = render
    result = quicklayout.plan_figure(
        panel,
        page={"w": 80, "h": 50},
        target="page",
        profile={},
        label_pt=8,
        fix_spec=False,
        solver=solver,
    )
    assert len(calls) == {"same": 1, "gap": 3, "twice": 3, "shifted_edge": 3}.get(next_step, 2)
    chosen = calls[-1] if next_step in ("ok", "gap", "twice", "shifted_edge") else calls[0]
    assert result["labels"][0]["x"] == pytest.approx(chosen["axes"][0]["ink"][0] * 80, abs=0.001)
    assert draws[-1] == result["panels"][0]["patches"]


def test_outer_pass_respects_the_existing_distance_to_a_shared_title(monkeypatch):
    a = _grid_with_shared_titles()
    monkeypatch.setattr(quicklayoutfig, "analyze", lambda _: a)
    m = {"elements": [{"gid": "fig.texts_0", "role": "text"}]}
    # 原来两侧都有 12 mm。共享标题会跟着轴走，每轮只加最小留白会让图越排越挤。
    assert quicklayoutfig.edge_clearance(m, 1.5) == [12, 12, 0, 0]
    a.shared[0].rect = [30, 8, 60, 12]
    assert quicklayoutfig.edge_clearance(m, 1.5)[1] > 12


@needs_worker
def test_auto_tries_both_widths_from_one_clean_render(manifests, monkeypatch):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    original = manifests["roomy"]
    panel = _static_panel(original)
    draws, widths = [], []

    def render(patches):
        draws.append(patches)
        return {"manifest": original, "warnings": []}

    def solver(payload):
        widths.append(payload["target"]["width_mm"])
        return {"ops": [], "error": "page_too_small"}

    panel.render = render
    with pytest.raises(quicklayout.QuickLayoutError) as exc:
        quicklayout.plan_figure(panel, page={"w": 210, "h": 297}, label_pt=8, solver=solver, **AUTO)
    assert exc.value.code == "page_too_small"
    assert widths == [original["size_mm"][0], 150.0]
    assert draws == [[]]


def test_solo_ignores_rounding_but_does_not_undo_an_actual_edit():
    original = [
        {"gid": "figure", "prop": "size_mm", "value": [150, 84.013]},
        {"gid": "axes_0", "prop": "position", "value": [0.0437, 0.0956, 0.9429, 0.8806]},
    ]
    proposal = [
        {"gid": "figure", "prop": "size_mm", "value": [150, 84.01]},
        {"gid": "axes_0", "prop": "position", "value": [0.0437, 0.0957, 0.9429, 0.8805]},
    ]
    assert quicklayout._same_solo_placement(original, proposal, (150, 84.01))
    assert not quicklayout._same_solo_placement([], proposal, (150, 84.01))
    assert not quicklayout._same_solo_placement(
        original, [*proposal, {"gid": "axes_0", "prop": "fontsize", "value": 8}], (150, 84.01)
    )
    proposal[1]["value"][2] += 0.001
    assert not quicklayout._same_solo_placement(original, proposal, (150, 84.01))


@needs_worker
def test_layout_engine_shrinks_but_the_reference_shape_comes_from_the_script(
    manifests, monkeypatch
):
    """tight/constrained 会在改字号时重新布局，不能把中间稿的宽高比当作脚本原样。"""
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    original = manifests["roomy"]
    panel = _static_panel(original)
    shapes = []

    def shrink(p, _width):
        p.manifest = json.loads(json.dumps(original))
        for e in p.manifest["elements"]:
            if e.get("role") == "axes":
                e["bbox"][3] *= 0.8
        return {"fontsize"}

    def solver(payload):
        shapes.extend(ax["source_plot_mm"] for ax in payload["axes"])
        return {"ops": [], "error": "page_too_small"}

    monkeypatch.setattr(quicklayout, "_downscale", shrink)
    with pytest.raises(quicklayout.QuickLayoutError, match="page_too_small"):
        quicklayout.plan_figure(
            panel, page={"w": 85, "h": 120}, target="page", profile={}, label_pt=8, solver=solver
        )
    for (w, h), m in zip(shapes, quicklayoutfig.analyze(original).mains, strict=True):
        assert h / w == pytest.approx((m.plot[3] - m.plot[1]) / (m.plot[2] - m.plot[0]), abs=1e-4)


@pytest.mark.parametrize("again", ["fits", "too_small", "bad_label", "bad_edge", "exact"])
def test_plot_ink_release_after_tick_precision_change(monkeypatch, again):
    """第一次相撞后把两档刻度都算上。保留合格版，最后才试去掉用不上的那部分。"""
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    panel = _static_panel({})
    draws = []
    lefts = []

    def render(patches):
        draws.append(list(patches))
        pos = {p["gid"]: p["value"] for p in patches if p["prop"] == "position"}
        x = pos.get("axes_0", [0.19])[0]
        # 图幅变化触发自动刻度格式切换。精度稳定后只用 11 mm。
        long_ticks = x >= 0.11 if again == "exact" else x == 0.1
        margin = 0.14 if long_ticks else 0.11
        els = [
            {"gid": "figure", "role": "figure", "bbox": [0, 0, 1, 1]},
            {"gid": "axes_0", "role": "axes", "bbox": [x, 0.2, 0.3, 0.6], "resizable": True},
            {"gid": "axes_1", "role": "axes", "bbox": [0.6, 0.2, 0.3, 0.6], "resizable": True},
            {"gid": "axes_0.texts_0", "role": "text", "bbox": [x - margin, 0.35, 0.05, 0.05]},
        ]
        return {"manifest": {"size_mm": [100, 70], "elements": els}}

    def solve(payload):
        ax = payload["axes"][0]
        lefts.append(round((ax["bbox"][0] - ax["deco_ink"][0]) * 100, 2))
        rnd = payload["round"]
        if rnd >= 5 and again == "too_small":
            return {"ops": [], "error": "page_too_small"}
        x = (
            [0.09, 0.10, 0.11, 0.17][rnd - 1]
            if rnd <= 4
            else (0.09 if again == "bad_edge" else 0.14)
        )
        y = 23 if rnd >= 5 and again == "bad_label" else 5
        return {
            "ops": [
                dict(op="figure.size", ref="f", w=100, h=70),
                dict(op="axes.position", ref="f", element_ref="e1", x=x, y=0.2, w=0.3, h=0.6),
                dict(op="axes.position", ref="f", element_ref="e2", x=0.6, y=0.2, w=0.3, h=0.6),
                dict(op="label.place", ref="f", x=20, y=y),
                dict(op="label.place", ref="f", x=60, y=5),
            ],
            "col_class": True,
        }

    panel.render = render
    out = quicklayout.plan_figure(
        panel,
        page={"w": 100, "h": 70},
        target="page",
        profile={},
        label_pt=8,
        fix_spec=False,
        solver=solve,
    )
    if again == "exact":
        assert len(lefts) == 4
    else:
        assert lefts[3:5] == [14.0, 11.0]
        assert len(lefts) <= 6
    saved = out["panels"][0]["patches"]
    assert draws[-1] == saved
    x = next(p["value"][0] for p in saved if p["gid"] == "axes_0" and p["prop"] == "position")
    assert x == pytest.approx(0.14 if again == "fits" else 0.17)
    assert [label["y"] for label in out["labels"]] == [5, 5]


@pytest.mark.parametrize("step", ["stable", "changes", "too_small", "legacy"])
def test_inside_can_remeasure_a_changed_axis_once_without_moving_the_frame(monkeypatch, step):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    panel = _static_panel({})
    calls = []
    draws = []

    def render(patches):
        draws.append(list(patches))
        # 改宽后纵刻度多出一位，第二次复核又换档，不能无限跟着它重画。
        width = 0.04 if step == "stable" else 0.04 + 0.01 * len(calls)
        els = [
            {"gid": "figure", "role": "figure", "bbox": [0, 0, 1, 1]},
            {"gid": "axes_0", "role": "axes", "bbox": [0.1, 0.2, 0.3, 0.6], "resizable": True},
            {"gid": "axes_1", "role": "axes", "bbox": [0.6, 0.2, 0.3, 0.6], "resizable": True},
            {
                "gid": "axes_1.yticklabels_0",
                "role": "ticklabel",
                "bbox": [0.6 - width, 0.3, width, 0.05],
            },
        ]
        return {"manifest": {"size_mm": [100, 70], "elements": els}}

    def solve(payload):
        calls.append(payload)
        if len(calls) == 2 and step == "too_small":
            return {"error": "page_too_small"}
        return {
            "ops": [
                dict(op="figure.size", ref="f", w=100, h=70),
                dict(op="axes.position", ref="f", element_ref="e1", x=0.1, y=0.2, w=0.3, h=0.6),
                dict(op="axes.position", ref="f", element_ref="e2", x=0.6, y=0.2, w=0.3, h=0.6),
            ],
            "frame": True,
            "col_class": step != "legacy",
        }

    panel.render = render
    out = quicklayout.plan_figure(
        panel,
        page={"w": 100, "h": 70},
        target="page",
        profile={},
        label_pt=8,
        canvas="keep",
        inside={"frame": [10, 14, 10, 14], "had": {}},
        fix_spec=False,
        solver=solve,
    )
    assert len(calls) == (1 if step in ("stable", "legacy") else 2)
    assert all(c["target"]["frame_mm"] == [10, 14, 10, 14] for c in calls)
    if len(calls) == 2:
        assert calls[1]["axes"][1]["ink"][0] < calls[0]["axes"][1]["ink"][0]
    assert not out["labels"]
    assert draws[-1] == out["panels"][0]["patches"]


@pytest.mark.parametrize("delta", [0.0, 0.0002])
def test_first_check_reuses_only_the_exact_frame_just_rendered(monkeypatch, delta):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    panel = _static_panel({})
    draws = []

    def render(patches):
        draws.append(list(patches))
        default = [0.1, 0.1, 0.8, 0.8]
        box = next((p["value"] for p in patches if p["prop"] == "position"), default)
        axis = {"gid": "axes_0", "role": "axes", "bbox": box, "resizable": True}
        fig = {"gid": "figure", "role": "figure", "bbox": [0, 0, 1, 1]}
        return {"manifest": {"size_mm": [100, 70], "elements": [fig, axis]}}

    def solver(payload):
        x = 0.1 + (delta if payload["round"] == 2 else 0)
        return {
            "ops": [
                dict(op="figure.size", ref="f", w=100, h=70),
                dict(op="axes.position", ref="f", element_ref="e1", x=x, y=0.1, w=0.8, h=0.8),
            ],
            "col_class": True,
        }

    def transaction(draw, base, *_):
        draw(base)
        return {"ok": True, "patches": base}

    monkeypatch.setattr(quicklayout.specfix, "transaction", transaction)
    panel.render = render
    options = dict(
        page={"w": 100, "h": 70},
        target="page",
        profile={},
        label_pt=8,
        solver=solver,
        pro_caps=frozenset({"layout_solo"}),
    )
    result = quicklayout.plan_figure(panel, **options)
    assert draws[-1] == result["panels"][0]["patches"]
    assert len(draws) == (3 if delta else 2)
    if not delta:
        panel.base = draws[-1]
        draws.clear()
        quicklayout.plan_figure(panel, fix_spec=False, **options)
        assert draws == [panel.base]


def test_solo_projection_uses_new_tick_extents_before_shrinking(monkeypatch):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    calls = []
    panel = _static_panel({})

    def render(patches):
        # 投影放大后标签收进图框。首次换档有一对冲突，之后边缘再随轴宽挪动两次。
        edge = min(0.24, 0.15 + len(calls) * 0.03)
        m = {
            "size_mm": [100, 70],
            "elements": [
                {
                    "gid": "axes_0",
                    "role": "axes3d",
                    "bbox": [0.29, 0.2, 0.42, 0.6],
                    "resizable": True,
                },
                {
                    "gid": "axes_0.xticklabels_2",
                    "role": "ticklabel",
                    "bbox": [edge, 0.67, 0.1, 0.05],
                },
            ],
        }
        return {"manifest": m}

    def solver(payload):
        ax = payload["axes"][0]
        calls.append(ax)
        x, y, w, h = ax["bbox"]
        return {
            "ops": [
                dict(op="figure.size", ref="f", w=100, h=70),
                dict(op="axes.position", ref="f", element_ref=ax["ref"], x=x, y=y, w=w, h=h),
            ],
            "col_class": True,
        }

    panel.render = render
    clash = {("text-overlap", ("axes_0.xticklabels_2", "axes_0.xticklabels_3")): 3}
    monkeypatch.setattr(quicklayout, "_clashes", lambda _: clash if len(calls) == 1 else {})
    quicklayout.plan_figure(
        panel,
        page={"w": 100, "h": 70},
        target="page",
        profile={},
        label_pt=8,
        fix_spec=False,
        solver=solver,
        pro_caps=frozenset({"layout_solo"}),
    )
    assert all("projection_max_mm" not in ax for ax in calls)
    assert [ax["ink"][0] for ax in calls] == pytest.approx([0.15, 0.18, 0.21, 0.24])


@needs_worker
def test_undo_positions_after_twin_layout_and_partial_replay():
    right, upper, shared = _run("twin_undo")
    for steps in (right, upper):
        start, placed, undo, reverse, partial, undo2, single, drag, swap, again, end = steps
        assert start != placed and placed[0] == placed[1]
        assert undo == undo2 == end == start
        assert drag != placed and drag[0] == drag[1]
        assert reverse == partial == single == swap == again == placed
    # 只共享数据范围的两个子图仍能独立移动。
    assert shared[6][0] != shared[0][0] and shared[6][1] == shared[0][1]


@needs_worker
def test_spec_safety_checks_measure_the_proposed_axes_in_the_target_frame(manifests, monkeypatch):
    """只缩图幅就修规范会让原来各有位置的刻度挤在一起，逐项试字号也修不动。"""
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    seen = []

    def record(panel, _profile):
        seen.append({p["gid"] for p in panel.patches if p["prop"] == "position"})
        quicklayout._render(panel, panel.patches)

    monkeypatch.setattr(quicklayout, "_spec_fix", record)
    panel = _static_panel(manifests["roomy"])
    scope = {}
    exec(IDENTITY_SOLVER, scope)
    out = quicklayout.plan_figure(
        panel,
        page={"w": 80, "h": 50},
        target="page",
        profile={},
        label_pt=8,
        fix_spec=True,
        solver=scope["solver"],
    )
    final = {p["gid"] for p in out["panels"][0]["patches"] if p["prop"] == "position"}
    assert final
    assert seen == [final]


@pytest.mark.parametrize("legacy", [False, True])
def test_shared_titles_stay_inside_when_the_whole_figure_shrinks(monkeypatch, legacy):
    """旧组件照原做法：共享标题只跟着子图走，写出的位置与从前一致（可能出框，由验收拦）。"""
    a = _grid_with_shared_titles()
    monkeypatch.setattr(quicklayoutfig, "analyze", lambda _: a)
    p = _static_panel({})
    p.legacy = legacy
    quicklayout._carry_texts(p, [60, 54], {})
    moved = {x["gid"]: x["value"] for x in p.patches}
    assert set(moved) == {"fig.texts_0", "fig.texts_1"}
    if legacy:
        (w0, h0), (w, h) = a.size, (60, 54)
        old = {m.gid: m.plot for m in a.mains}
        new = {
            g: [r[0] / w0 * w, r[1] / h0 * h, r[2] / w0 * w, r[3] / h0 * h] for g, r in old.items()
        }
        follows = dict(quicklayoutfig.follow(a, new)[1])
        for t in a.shared:
            raw = quicklayoutfig.anchor_for(t.rect, t.anchor, a.size, follows[t.gid], (w, h))
            assert moved[t.gid] == raw
        return
    for text in a.shared:
        for i, size in enumerate((60, 54)):
            start = text.rect[i]
            start += moved[text.gid][i] * size - text.anchor[i] * a.size[i]
            assert start >= 0.49
            assert start + text.rect[i + 2] - text.rect[i] <= size - 0.49


@needs_worker
def test_auto_tries_a_larger_default_for_a_cramped_subrow_only(monkeypatch, manifests):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    monkeypatch.setattr(quicklayoutfig, "crowded_subrow", lambda a, gap: True)
    seen = []

    def solver(payload):
        seen.append(payload["target"]["width_mm"])
        return {"ops": [], "error": "page_too_small"}

    panel = _static_panel(manifests["roomy"])
    with pytest.raises(quicklayout.QuickLayoutError, match="page_too_small"):
        quicklayout.plan_figure(panel, page={"w": 210, "h": 297}, label_pt=8, solver=solver, **AUTO)
    assert seen == [150, 80]
    seen.clear()
    with pytest.raises(quicklayout.QuickLayoutError, match="page_too_small"):
        quicklayout.plan_figure(
            panel,
            page={"w": 80, "h": 86},
            label_pt=8,
            profile={},
            target="page",
            fix_spec=False,
            solver=solver,
        )
    assert seen == [80]


@needs_worker
@pytest.mark.parametrize("glyphs_touch", [True, False])
def test_initial_tick_overlap_only_suggests_a_width_to_the_solver(
    monkeypatch, manifests, glyphs_touch
):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    crossing = ("axes_0.xticklabels_0", "axes_0.xticklabels_1")
    issue = quicklayout.interference.CHECK_TEXT_OVERLAP
    monkeypatch.setattr(quicklayout, "_clashes", lambda _: {(issue, crossing): 2.0})
    monkeypatch.setattr(
        quicklayout.textink, "clear_pairs", lambda *_: set() if glyphs_touch else {crossing}
    )
    seen = []

    def measured(a, manifest, conflicts):
        assert conflicts == [crossing]
        return {a.mains[0].gid: 34.75}

    monkeypatch.setattr(quicklayoutfig, "tick_minimums", measured)

    def solver(payload):
        seen.extend(payload["axes"])
        return {"ops": [], "error": "page_too_small"}

    with pytest.raises(quicklayout.QuickLayoutError, match="page_too_small"):
        quicklayout.plan_figure(
            _static_panel(manifests["roomy"]),
            page={"w": 80, "h": 50},
            label_pt=8,
            profile={},
            target="page",
            fix_spec=False,
            solver=solver,
        )
    if glyphs_touch:
        assert seen[0]["min_width_mm"] == 34.75
        assert all("min_width_mm" not in ax for ax in seen[1:])
    else:
        assert all("min_width_mm" not in ax for ax in seen)


@pytest.fixture
def labelled_target():
    q = quicklayoutfig
    mains = [
        q.MainAxes(gid, [x, 10, x + 30, 36], [x, 10, x + 30, 36], False)
        for gid, x in (("a", 5), ("b", 45))
    ]
    labels = [
        q.Label("fig.texts_" + str(i), [x, 4, x + 3, 8], (x / 80, 0.1), i, gid)
        for i, (gid, x) in enumerate((("a", 5), ("b", 45)))
    ]
    a = q.Analysis((80, 40), mains, [], [], labels, [], "move", group_of={"a": "a", "b": "b"})
    base = [
        {"gid": "figure", "prop": "size_mm", "value": [80, 40]},
        *[
            {"gid": m.gid, "prop": "position", "value": q.position_value(m.plot, a.size)}
            for m in mains
        ],
        *[{"gid": t.gid, "prop": "pos_frac", "value": list(t.anchor)} for t in labels],
    ]

    return a, base


def test_keep_complete_layout_only_if_the_current_gaps_and_labels_are_valid(labelled_target):
    a, base = labelled_target

    def valid(patches, gap=1.5):
        return quicklayout._pinned_figure(
            a, patches, gap=gap, padding=2, classes=quicklayoutfig.column_classes(a), subrows=[]
        )

    assert valid(base)
    assert not valid(base[1:])
    assert not valid(base[:-1])
    assert not valid(base[:2] + base[3:])
    assert not valid(base, gap=14)
    a.labels[0].rect = [1, 4, 4, 8]
    assert not valid(base)


def test_tidy_skips_only_valid_pinned_lettered_equal_figures(monkeypatch, labelled_target):
    a, base = labelled_target
    q = quicklayout
    monkeypatch.setattr(quicklayoutfig, "analyze", lambda _: a)
    clashes = {}
    monkeypatch.setattr(q, "_clashes", lambda _: clashes)
    monkeypatch.setattr(q, "_frame_mm", lambda _: [1] * 4)
    monkeypatch.setattr(q, "check", lambda *args, **kwargs: [])
    calls = []
    monkeypatch.setattr(q, "_layout_inside", lambda *args, **kwargs: calls.append(kwargs["frame"]))
    p = q.Panel("k", "x.py", [], [0, 0, 80, 40], None, patches=base, equal_aspect=True)

    def tidy():
        return q._tidy_insides(
            [p],
            [],
            {"k": {}},
            tw=80,
            gap_mm=3,
            padding=2,
            profile={},
            label_pt=8,
            page_h=None,
            solver=None,
            bind=None,
            clearance={},
        )

    assert not tidy() and not calls
    clashes["overlap"] = 1
    assert tidy()
    clashes.clear()
    p.equal_aspect = False
    assert tidy()
    p.equal_aspect = True
    p.patches = base[:-1]
    assert tidy()
    p.patches = base
    a.label_mode = "add"
    assert tidy() and len(calls) == 4


def test_failed_height_measurement_restores_the_worker(monkeypatch):
    q = quicklayout
    base = [{"gid": "figure", "prop": "size_mm", "value": [80, 42]}]
    rendered = []

    def render(patches):
        rendered.append(patches)
        return {"manifest": {"size_mm": patches[0]["value"], "elements": [{"role": "figure"}]}}

    def fail(p, *args, frame):
        assert frame is None
        q._render(p, [{"value": [80, 200]}])
        raise q.QuickLayoutError("not_converged")

    p = q.Panel("k", "x.py", [], [1, 1, 80, 42], render, patches=base, size_mm=[80, 42])
    p.manifest = {"size_mm": p.size_mm, "elements": [{"role": "figure"}]}
    monkeypatch.setattr(q, "_layout_inside", fail)
    assert not q._refit_compound(p, {}, {}, 8, None)
    assert len(rendered) == 2 and rendered[-1] == p.patches == base
    assert p.size_mm == [80, 42] and p.box == [1, 1, 80, 42]


@needs_worker
def test_mixed_lettered_whole_row_can_request_its_measured_height():
    # 只缩图幅时，左侧长刻度伸出图框；右图等比例，外层不替它们安排轴位置。
    solver = (
        NESTED
        + r"""
def labelled_square():
    fig = roomy_labelled()
    fig.axes[0].set_yticklabels(["1234567", "1234568"])
    fig.axes[1].set_aspect("equal")
    return fig

place = outer
def outer(payload):
    plan = place(payload)
    width, height = payload["panels"][0]["source_plot_mm"]
    if width == 77 and height == 58:
        for op in plan["ops"]:
            if op["ref"] == "p1" and "h" in op:
                op["h"] = height
            if op["ref"] == "p2" and "y" in op:
                op["y"] += 8
    return plan

reflow = inner
def inner(payload):
    plan = reflow(payload)
    if payload["arrange"]["canvas"] == "fit":
        plan["ops"][0]["h"] = 58
        plan["ops"][1].update(x=0.30, w=0.21)
    plan["label_grid"] = True
    for item, x in zip(payload["label"]["items"], [4, 45]):
        plan["ops"].append(dict(op="text.place", ref="f", element_ref=item["ref"], x=x, y=3))
    return plan
"""
    )
    r = _run("multi", solver, "labelled_square,roomy", "inner")
    assert r["ok"], r
    refits = [q for q in r["seen"] if q["arrange"]["canvas"] == "fit"]
    assert len(refits) == 1 and refits[0]["label"]["mode"] == "move"
    assert r["out"]["panels"][0]["box"] == [1.5, 1.5, 77, 58]
    assert r["out"]["panels"][1]["box"] == [1.5, 62.5, 77, 50]
    assert [x["key"] for x in r["out"]["labels"]] == ["k1"]


def _axes_element(gid, bbox, **more):
    return {"gid": gid, "role": "axes", "bbox": bbox, "editable": [], **more}


def test_older_component_keeps_previous_axis_recognition():
    elements = [
        _axes_element("axes_0", [0.1, 0.1, 0.35, 0.8]),
        {"gid": "axes_1", "role": "axes3d", "bbox": [0.55, 0.1, 0.35, 0.8], "editable": []},
        {
            "gid": "fig.legend",
            "role": "legend",
            "bbox": [0.0, 0.45, 0.08, 0.1],
            "editable": [
                {"prop": "loc", "value": "center left"},
                {"prop": "loc_anchor", "value": None},
            ],
        },
    ]
    manifest = {"size_mm": [180.0, 100.0], "elements": elements}
    new = quicklayoutfig.analyze(manifest)
    old = quicklayoutfig.analyze({**manifest, quicklayoutfig.LEGACY: True})
    assert [m.gid for m in new.mains] == ["axes_0", "axes_1"]
    assert [m.gid for m in old.mains] == ["axes_0"]
    assert new.edge_legends and not old.edge_legends


def test_older_component_keeps_previous_colorbar_room():
    elements = [
        _axes_element("axes_0", [0.05, 0.1, 0.35, 0.8]),
        _axes_element("axes_1", [0.45, 0.1, 0.35, 0.8]),
        _axes_element("axes_2", [0.85, 0.1, 0.03, 0.8], is_colorbar=True),
        {"gid": "axes_2.colorbar", "role": "colorbar", "owner_gids": ["axes_0", "axes_1"]},
    ]
    a = quicklayoutfig.analyze({"size_mm": [180.0, 100.0], "elements": elements})
    bar = a.colorbars[0]
    left = a.mains[0]
    assert quicklayoutfig.deco_ink(a, left)[2] < bar.ink[0]  # 只给靠色条的那一列让位
    a.legacy = True
    assert quicklayoutfig.deco_ink(a, left)[2] == bar.ink[2]


@pytest.mark.parametrize(("side", "rejected"), [(14.0, True), (30.0, False)])
def test_fixed_canvas_rejects_subplots_shrunk_beyond_reading(side, rejected):
    def manifest(mm):
        boxes = [
            _axes_element(f"axes_{i}", [x, 0.2, mm / 180, mm / 150])
            for i, x in enumerate((0.1, 0.55))
        ]
        return {"size_mm": [180.0, 150.0], "elements": boxes}

    after = quicklayoutfig.analyze(manifest(side))
    page = {"w": 180, "h": 150}
    assert quicklayout._shrunk_away(manifest(44.0), after, page) is rejected


@pytest.mark.parametrize(("caps", "why"), [({"layout_solo"}, "no_axes"), (set(), "")])
def test_figure_without_axes_says_so_only_under_a_newer_component(monkeypatch, caps, why):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    with pytest.raises(quicklayout.QuickLayoutError) as exc:
        quicklayout.plan_figure(
            _static_panel(
                {"size_mm": [80.0, 60.0], "elements": [{"gid": "figure", "role": "figure"}]}
            ),
            page={"w": 210, "h": 297},
            target="auto",
            profile={},
            label_pt=8,
            pro_caps=frozenset(caps),
        )
    assert (exc.value.code, exc.value.why) == ("too_few", why)
