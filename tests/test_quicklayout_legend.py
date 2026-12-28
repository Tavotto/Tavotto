"""一键排版的图内重叠（ADR 0199 §六，2026-12-14 修订，issue #2857）：图例压住数据墨迹 / 刻度 / 轴标题是硬条件。

先自动给图例换位置（轴内空白处，不行放到轴外上方），挪不开才整份作废并点名是哪张图。判据不另写，用预检同一套干涉检测
（`interference.detect`）；这里的真实几何来自 worker 解释器里真渲染的 manifest 与真 specfix（字号修到规范后图例变宽才是 bug 的来路）。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tavotto.engine import pool, quicklayout

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
ENGINE_DIR = SRC / "tavotto" / "engine"

try:
    WORKER_PY = pool.find_worker_python()
except Exception:  # noqa: BLE001 — 没有带 matplotlib 的解释器：真几何用例跳过
    WORKER_PY = None

needs_worker = pytest.mark.skipif(WORKER_PY is None, reason="no worker python with matplotlib")

DRIVER = r"""
import json, sys
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2])
import logging; logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
import numpy as np, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from tavotto.engine import manifest, overrides, profiles
from tavotto.engine import quicklayout as ql
ql.licensed = lambda: True

def render_of(fig):
    st = overrides.FigState(fig); manifest.instrument(st)
    def render(patches):
        w = overrides.apply(st, patches) or []
        return {"manifest": manifest.build_manifest(st, "S"), "warnings": [str(x) for x in w]}
    return render

def small(size=5, labels=("Catalyst, k = 0.125", "Blank")):
    # 图例字号 5 pt 时放得进轴里；规范把字号提上去之后图例变宽，被挤出轴外压住 y 轴刻度（issue #2857 的 (e)）
    fig, ax = plt.subplots(figsize=(70 / 25.4, 45 / 25.4))
    x = np.linspace(0, 1, 50)
    ax.plot(x, x ** 2, label=labels[0]); ax.plot(x, x, label=labels[1])
    ax.set_ylim(0, 1.05); ax.legend(loc="lower right", fontsize=size)
    ax.set_xlabel("t", fontsize=size); ax.set_ylabel("y", fontsize=size)
    for t in ax.get_xticklabels() + ax.get_yticklabels():
        t.set_fontsize(size)
    return fig

def wide():
    # 图例（9 pt）比轴宽：tight 布局把轴挤窄，图例压住 y 轴刻度和曲线（issue #2857 的 (e)）；轴外上方有地方放
    fig, ax = plt.subplots(figsize=(60 / 25.4, 45 / 25.4), layout="tight")
    x = np.linspace(0, 1, 50)
    ax.plot(x, x ** 3, label="Catalyst k = 0.125"); ax.plot(x, x ** 2 * 0.5, label="Blank")
    ax.set_ylim(0, 1.05); ax.legend(loc="lower right", fontsize=9)
    ax.set_xlabel("t"); ax.set_ylabel("y")
    return fig

def hopeless():
    # 十二个条目、满是数据：轴内没有空白处，轴外上方又压着标题 → 挪不开
    fig, ax = plt.subplots(figsize=(48 / 25.4, 40 / 25.4))
    x = np.linspace(0, 1, 50)
    for i in range(12):
        ax.plot(x, x * (i + 1) / 12, label=f"Series number {i}")
    ax.set_title("Title that sits right above the axes")
    ax.legend(loc="center")
    return fig

def bars():
    fig, ax = plt.subplots(figsize=(60 / 25.4, 45 / 25.4), layout="tight")
    ax.bar(["A", "B", "C", "D"], [3, 5, 4, 6], label="Series one"); ax.bar(["A", "B", "C", "D"], [2, 3, 1, 5], label="Second")
    ax.legend(loc="upper right", fontsize=9); ax.set_xlabel("g"); ax.set_ylabel("v")
    return fig

def plain(title=None):
    # matplotlib 默认留白（没开 tight / constrained）：曲线铺满全轴，轴内没有空白，轴外上方在图幅里也没有余地
    fig, ax = plt.subplots(figsize=(3.4, 2.6))
    x = np.linspace(0, 10, 60)
    ax.plot(x, np.sin(x), label="A"); ax.plot(x, np.cos(x * 1.5), label="B"); ax.plot(x, np.sin(x * 2 + 2), label="C")
    ax.set_xlabel("Time (s)"); ax.set_ylabel("Signal (a.u.)"); ax.legend(loc="upper right")
    if title:
        ax.set_title(title)
    return fig

def pinned_cols():
    # 作者自己把图例排成一列以外的样子：不改
    fig = plain(); fig.axes[0].legend(loc="upper right", ncol=2)
    return fig

def long_names():
    # 一行放不下：照旧竖着排
    fig = plain(); ax = fig.axes[0]
    ax.legend(ax.lines, ["Catalyst A at 300 K", "Catalyst B at 350 K", "Reference blank run"], loc="upper right")
    return fig

def wider_than_axes():
    # 一行比子图宽、但还在图幅里（配合求解器右边多留的 9 mm）：同样照旧竖着排
    return plain()

def titled():
    return plain("A fairly long title over the axes")

def logaxis():
    fig, ax = plt.subplots(figsize=(60 / 25.4, 45 / 25.4), layout="tight")
    x = np.logspace(0, 3, 30)
    ax.loglog(x, x ** 1.5, label="Power law fit"); ax.loglog(x, x, label="Linear")
    ax.legend(loc="upper left", fontsize=9); ax.set_xlabel("x"); ax.set_ylabel("y")
    return fig

mode = sys.argv[3]
name = sys.argv[4]
fig = globals()[name]()
r = render_of(fig)
p = ql.Panel(key="k", rel_id="s.py", base=[], box=[0, 0, 60, 45], render=r)
ql._render(p, [])
if mode == "fix":
    before = ql.legend_issues(p.manifest)
    moved = ql._fix_legends(p)
    after = ql.legend_issues(p.manifest)
    # 冷启动：换一张新图把最终的全量覆盖重放一遍（前端最后看到的就是它）。tight 布局下轴外图例让热态与冷启动的轴宽差几个百分点，
    # 所以这里不比 bbox，只看冷启动那份里图例还压不压东西
    cold = render_of(globals()[name]())(p.patches)["manifest"]
    same = ql.legend_issues(cold) == []
    lg = next(e for e in p.manifest["elements"] if e["role"] == "legend")
    print(json.dumps({"before": before, "after": after, "moved": moved, "patches": p.patches, "same": same, "bbox": lg["bbox"]}))
elif mode == "memo":
    calls = []
    inner = p.render
    p.render = lambda patches: (calls.append(1), inner(patches))[1]
    ql._fix_legends(p)
    first = len(calls)
    ql._fix_legends(p)
    print(json.dumps({"first": first, "second": len(calls) - first}))
elif mode == "rounds":
    # 两轮：先在原来的子图里给图例找位置，再改子图（第 5 个参数：narrow = 变窄，taller = 变高）后走下一轮
    def state():
        els = p.manifest["elements"]; lg = next(e for e in els if e["role"] == "legend")["bbox"]; ax = next(e for e in els if e["role"] == "axes")["bbox"]
        t = next((e["bbox"] for e in els if e["role"] == "title" and e["bbox"][2] > 0), None)
        return {"ncol": [x["value"] for x in p.patches if x["prop"] == "ncol"], "over": (lg[0] + lg[2] - ax[0] - ax[2]) * p.size_mm[0],
                "right": lg[0] + lg[2], "issues": ql.legend_issues(p.manifest), "title_gap": t and (t[1] - lg[1] - lg[3]) * p.size_mm[1]}
    ql._fix_legends(p, force=ql._park_legends(p) if sys.argv[-1] == "forced" else None, grow=True)
    first = state()
    box = [0.125, 0.15, 0.55, 0.6] if sys.argv[5] == "narrow" else [0.125, 0.1, 0.775, 0.85]
    ql._render(p, [*p.patches, {"gid": "axes_0", "prop": "position", "value": box}]); p.patches = [*p.patches, {"gid": "axes_0", "prop": "position", "value": box}]
    changed = state()
    ql._fix_legends(p, grow=True)
    print(json.dumps({"first": first, "changed": changed, "second": state()}))
elif mode == "rewind":
    # 每次重来的第 1 轮，求解器收到的图幅与子图外框都该是原图的样子；头一次故意交回一份超高的版面，逼它换列数
    seen = {}; tries = 0
    def solver(payload):
        global tries
        if payload["round"] == 1:
            tries += 1
            seen[tries] = [[*q["size_mm"], *q["elements"][0]["bbox"]] for q in payload["panels"]]
        tw = payload["target"]["width_mm"]; ops = []; y = 2; tall = 150 if tries == 1 else 60
        for q in payload["panels"]:
            ops += [{"op": "panel.place", "ref": q["ref"], "x": 2, "y": y, "w": tw - 4, "h": tall},
                    {"op": "figure.size", "ref": q["ref"], "w": tw - 4, "h": tall},
                    {"op": "axes.position", "ref": q["ref"], "element_ref": q["elements"][0]["ref"], "x": 0.25, "y": 0.4, "w": 0.6, "h": 0.35}]
            y += tall + 5
        return {"ops": ops, "grid": {"rows": 2, "cols": 1, "cells": {q["ref"]: [i, 0] for i, q in enumerate(payload["panels"])}}}
    fn = globals()[name]
    ps = [ql.Panel(key=f"k{i}", rel_id="s.py", base=[], box=[0, i * 50, 70, 45], render=render_of(fn())) for i in range(2)]
    try:
        ql.plan(ps, [], page={"w": 85, "h": 200, "margin": 0}, target="single", gap_mm=3, profile=profiles.load(), label_pt=8, fix_spec=False, solver=solver)
    except ql.QuickLayoutError:
        pass
    print(json.dumps({"tries": tries, "first": seen[1], "again": seen[max(seen)]}))
elif mode == "plan":
    def roomy(payload):
        # 按上一轮量到的真实占位留白（真求解器做的就是这件事）：第 1 轮轴高 20 mm、之后 30 mm，四周让出文字与图例
        tw = payload["target"]["width_mm"]; gap = payload["target"]["gap_mm"]; pad = 2.0; y = pad; tall = 20 if payload["round"] == 1 else 30
        ops = []
        for q in payload["panels"]:
            fw, fh = q["size_mm"]; ink = q["ink_bbox"]; e = q["elements"][0]; b = e["bbox"]
            l, t = (b[0] - ink[0]) * fw + 1, (b[1] - ink[1]) * fh + 1
            r, d = max(0, ink[2] - b[0] - b[2]) * fw + (9 if name == "wider_than_axes" else 1), (ink[3] - b[1] - b[3]) * fh + 1
            w, h = tw - 2 * pad, t + tall + d
            ops += [
                {"op": "panel.place", "ref": q["ref"], "x": pad, "y": y, "w": w, "h": h},
                {"op": "figure.size", "ref": q["ref"], "w": w, "h": h},
                {"op": "axes.position", "ref": q["ref"], "element_ref": e["ref"], "x": l / w, "y": t / h, "w": (w - l - r) / w, "h": tall / h},
            ]
            y += h + gap
        return {"ops": ops}
    def solver(payload):
        # 两张图上下叠放、各占满栏宽（假求解器：只管图幅与摆放，轴位置原样）
        tw = payload["target"]["width_mm"]; gap = payload["target"]["gap_mm"]
        ops = []
        for i, q in enumerate(payload["panels"]):
            y = i * (45 + gap)
            ops += [
                {"op": "panel.place", "ref": q["ref"], "x": 0, "y": y, "w": tw, "h": 45},
                {"op": "figure.size", "ref": q["ref"], "w": tw, "h": 45},
                {"op": "label.place", "ref": q["ref"], "x": 2, "y": y + 2},
            ]
        return {"ops": ops}
    fn = globals()[name]
    ps = [ql.Panel(key=f"k{i}", rel_id="s.py", base=[], box=[0, i * 50, 70, 45], render=render_of(fn())) for i in range(2)]
    try:
        out = ql.plan(ps, [], page={"w": 85, "h": 200, "margin": 0}, target="single", gap_mm=3,
                      profile=profiles.load(), label_pt=8, fix_spec=sys.argv[5] == "spec", solver=roomy if sys.argv[-1] == "roomy" else solver)
        floor = profiles.load()["absolute_min_font_size_pt"]
        def legend_el(q):
            return next(e for e in q.manifest["elements"] if e["role"] == "legend")
        def title_gap(q):
            t = next((e for e in q.manifest["elements"] if e["role"] == "title" and e["bbox"][2] > 0), None)
            b = legend_el(q)["bbox"]
            return None if t is None else (t["bbox"][1] - b[1] - b[3]) * q.size_mm[1]
        print(json.dumps({"ok": True, "after": [ql.legend_issues(q.manifest) for q in ps],
                          "notes": out["notes"], "floor": floor,
                          "legend_fonts": [[x["value"] for x in q["patches"] if x["prop"] == "fontsize" and ".legend" in x["gid"]] for q in out["panels"]],
                          "legend_bbox": [legend_el(q)["bbox"] for q in ps],
                          "title_gap": [title_gap(q) for q in ps],
                          "ncol": [[x["value"] for x in q["patches"] if x["prop"] == "ncol"] for q in out["panels"]],
                          "over": [round((legend_el(q)["bbox"][0] + legend_el(q)["bbox"][2] - a["bbox"][0] - a["bbox"][2]) * q.size_mm[0], 2)
                                   for q in ps for a in q.manifest["elements"] if a["role"] == "axes"],
                          "legend_pos": [[(x["prop"], x["value"]) for x in q["patches"] if x["gid"].endswith(".legend") and x["prop"] in ("loc", "loc_anchor")] for q in out["panels"]]}))
    except ql.QuickLayoutError as e:
        print(json.dumps({"ok": False, "code": e.code, "refs": list(e.refs), "why": e.why,
                          "after": [ql.legend_issues(q.manifest) for q in ps]}))
"""


def _run(*args: str) -> dict:
    proc = subprocess.run(
        [WORKER_PY, "-c", DRIVER, str(ENGINE_DIR), str(SRC), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


# ---------------------------------------------------------------------------
# 判据：与预检同一套干涉检测，只认「确定」
# ---------------------------------------------------------------------------
def _manifest(*els):
    return {
        "size_mm": [50.0, 40.0],
        "elements": [{"gid": "figure", "role": "figure", "bbox": [0, 0, 1, 1]}, *els],
    }


def _text(gid, role, bbox):
    return {"gid": gid, "role": role, "bbox": list(bbox), "editable": []}


def test_legend_on_tick_labels_is_flagged_and_far_away_legend_is_not():
    on = _manifest(
        _text("axes_0.legend", "legend", [0.05, 0.4, 0.3, 0.1]),
        _text("axes_0.yticklabels_1", "ticklabel", [0.02, 0.42, 0.1, 0.06]),
    )
    assert quicklayout.legend_issues(on) == [{"legend": "axes_0.legend", "kind": "text"}]
    off = _manifest(
        _text("axes_0.legend", "legend", [0.5, 0.1, 0.3, 0.1]),
        _text("axes_0.yticklabels_1", "ticklabel", [0.02, 0.42, 0.1, 0.06]),
    )
    assert quicklayout.legend_issues(off) == []


def test_legend_over_axis_label_and_title_are_flagged_too():
    for role in ("axis_label", "title"):
        m = _manifest(
            _text("axes_0.legend", "legend", [0.2, 0.0, 0.4, 0.1]),
            _text(f"axes_0.{role}", role, [0.25, 0.02, 0.3, 0.06]),
        )
        assert quicklayout.legend_issues(m) == [{"legend": "axes_0.legend", "kind": "text"}], role


def test_legend_inside_another_subplots_plot_area_is_flagged_and_inside_own_is_not():
    """上下叠放的两个子图：下面那个的图例被摆到轴外上方时落进了上面子图的绘图区——`legend-over-data` 只查自己子图，要靠 text-over-axes。"""

    def fig(legend_bbox):
        return _manifest(
            {
                "gid": "axes_0",
                "role": "axes",
                "bbox": [0.1, 0.05, 0.8, 0.4],
                "editable": [{"prop": "position", "value": [0.1, 0.55, 0.8, 0.4]}],
            },
            {
                "gid": "axes_1",
                "role": "axes",
                "bbox": [0.1, 0.55, 0.8, 0.4],
                "editable": [{"prop": "position", "value": [0.1, 0.05, 0.8, 0.4]}],
            },
            _text("axes_1.legend", "legend", legend_bbox),
        )

    assert quicklayout.legend_issues(fig([0.15, 0.3, 0.3, 0.1])) == [
        {"legend": "axes_1.legend", "kind": "axes"}
    ]
    assert quicklayout.legend_issues(fig([0.15, 0.6, 0.3, 0.1])) == []  # 在自己子图里


def test_check_reports_legend_overlap_as_a_hard_metric():
    p = quicklayout.Panel(
        key="k", rel_id="k.pdf", base=[], box=[1.5, 1.5, 50, 40], render=lambda _p: {}
    )
    p.size_mm = [50.0, 40.0]
    p.manifest = _manifest(
        {
            "gid": "figure",
            "role": "figure",
            "bbox": [0, 0, 1, 1],
            "ink_bbox": [0.02, 0.1, 0.98, 0.98],
        },
        _text("axes_0.legend", "legend", [0.05, 0.4, 0.3, 0.1]),
        _text("axes_0.yticklabels_1", "ticklabel", [0.02, 0.42, 0.1, 0.06]),
    )
    bad = quicklayout.check([p], 60, 3, 1, [], 8)
    assert {"metric": "legend_overlap", "ref": "k", "kind": "text"} in bad
    assert not quicklayout._negligible(bad)


# ---------------------------------------------------------------------------
# 真渲染：先挪图例，挪不开才失败
# ---------------------------------------------------------------------------
@needs_worker
@pytest.mark.parametrize("name", ["wide", "bars", "logaxis"])
def test_overlapping_legend_is_moved_clear_in_hot_state_and_in_cold_replay(name):
    got = _run("fix", name)
    assert got["before"], "复现图本身就该有图例重叠，否则这条用例什么都没证明"
    assert got["moved"] and got["after"] == []
    assert any(x["prop"] == "loc" for x in got["patches"])
    x, y, w, h = got["bbox"]  # 放到轴外上方也不许飞出图幅（出了图幅就不「压住」什么，那是假的通过）
    assert x >= -0.001 and y >= -0.001 and x + w <= 1.001 and y + h <= 1.001
    assert got["same"]  # 冷启动全量重放出来的那份里，图例同样不压任何东西


@needs_worker
def test_unmovable_legend_stays_put_and_check_names_it():
    got = _run("fix", "hopeless")
    assert got["before"] and got["after"], "挪不开的图例不许被硬挪到别处假装解决"
    assert got["patches"] == []  # 试过的候选都不成：覆盖列表原样，不留半截位置


@needs_worker
def test_spec_fix_widening_the_legend_is_caught_and_moved_in_a_real_plan():
    """字号修到规范后图例变宽：整条链路（真 specfix + 真渲染）走完，每张图的最终几何里图例都不压东西。"""
    got = _run("plan", "small", "spec")
    assert got["ok"] is True, got
    assert got["after"] == [[], []]
    # 字号确实修到了规范（图例字号 ≥ 下限、没有「还有几处字号没修到规范」的备注）：不是靠把字号留小才不重叠
    assert not [n for n in got["notes"] if n["code"] == "spec_not_fixed"]
    assert (
        all(v >= got["floor"] for fonts in got["legend_fonts"] for v in fonts)
        and got["legend_fonts"][0]
    )
    # 图例换过位置，且外框都落在图幅里
    assert all(pos for pos in got["legend_pos"])
    for x, y, w, h in got["legend_bbox"]:
        assert x >= -0.001 and y >= -0.001 and x + w <= 1.001 and y + h <= 1.001


@needs_worker
def test_default_margins_make_room_for_the_legend_above_the_axes():
    """matplotlib 默认留白的图，轴外上方在图幅里没有余地：图例先放上去，下一轮按它的占位加高（2026-12-26 真机查出：从前
    挪不出去，2 列一律判不合格，三张普通折线图排成 150 × 351 mm 的一长条）。"""
    got = _run("plan", "plain", "nospec", "roomy")
    assert got["ok"] is True, got
    assert got["after"] == [[], []]
    assert all(["loc_anchor", [0.0, 1.02]] in pos for pos in got["legend_pos"]), got["legend_pos"]
    for x, y, w, h in got["legend_bbox"]:  # 最后确实在图幅里，不是飞出去蒙混过关
        assert x >= -0.001 and y >= -0.001 and x + w <= 1.001 and y + h <= 1.001


@needs_worker
@pytest.mark.parametrize(
    ("name", "ncol"),
    [("plain", [3]), ("pinned_cols", []), ("long_names", []), ("wider_than_axes", [])],
)
def test_a_legend_above_the_axes_is_one_row_when_it_fits(name, ncol):
    """放到轴外上方的图例排成一行；一行放不下照旧竖着，作者自己设过列数的不碰。"""
    got = _run("plan", name, "nospec", "roomy")
    assert got["ok"] is True, got
    assert got["after"] == [[], []]
    assert got["ncol"] == [ncol, ncol]
    if ncol:
        assert all(v <= 0.5 for v in got["over"]), got["over"]  # 不比子图宽


@needs_worker
def test_a_one_row_legend_goes_back_to_a_column_when_the_axes_get_narrower():
    """第一轮放得下一行，后面几轮子图变窄、图例比子图宽了（仍在图幅里、什么也没压到）：退回竖排，不许就这么留着。"""
    got = _run("rounds", "plain", "narrow")
    assert got["first"]["ncol"] == [3] and got["first"]["over"] <= 0.5, got
    assert got["changed"]["over"] > 0.5 and got["changed"]["right"] <= 1.001, got  # 场景成立
    assert got["second"]["ncol"] == [] and got["second"]["over"] <= 0.5, got
    assert got["second"]["issues"] == []


@needs_worker
@pytest.mark.parametrize("how", ["normal", "forced"])
def test_a_legend_above_the_title_is_realigned_however_it_got_there(how):
    """放到标题上方的图例，子图变高后按新的轴高重新对准。规范修正失败、先停到轴外再找位置（`force`）放上去的也一样。"""
    got = _run("rounds", "titled", "taller", how)
    assert got["first"]["title_gap"] == pytest.approx(2.96, abs=0.1), got
    assert got["changed"]["title_gap"] > 3.3, got  # 场景成立：不重新对准就被拉开
    assert got["second"]["title_gap"] == pytest.approx(2.96, abs=0.1), got


@needs_worker
def test_changing_the_column_count_starts_over_from_the_original_shape():
    """页高超限、加一列重排时，子图的比例要从原图出发。从前只退了图幅，子图位置与图例还是上一次列数下的样子：绘图区被拉成
    又窄又高（六张图实测宽高比 0.80，直接按 3 列排是 1.19）。"""
    got = _run("rewind", "plain")
    assert got["tries"] >= 2, got
    for first, again in zip(got["first"], got["again"], strict=True):
        assert again == pytest.approx(first, abs=1e-3)


@needs_worker
def test_a_legend_above_the_axes_stays_clear_of_the_title():
    got = _run("plan", "titled", "nospec", "roomy")
    assert got["ok"] is True, got
    assert got["after"] == [[], []]
    # 放到标题上方：1.2 mm + 图例自带的外边距（borderaxespad 0.5 × 10 pt ≈ 1.76 mm）。轴高变了要重新对准，不许忽大忽小
    assert all(abs(g - 2.96) < 0.1 for g in got["title_gap"]), got["title_gap"]
    assert all(b[1] >= -0.001 for b in got["legend_bbox"])


@needs_worker
def test_a_plan_whose_legend_cannot_be_moved_is_void_and_names_the_figure():
    got = _run("plan", "hopeless", "nospec")
    assert got["ok"] is False and got["code"] == "not_converged"
    assert got["why"] == "legend_overlap"
    assert got["refs"] == ["k0", "k1"]


@needs_worker
def test_a_legend_that_could_not_be_moved_is_not_retried_on_the_same_geometry():
    """挪不开的图例每轮每图重试一遍候选会拖慢排版（9 次真渲染）：同样的几何下只试一次。"""
    got = _run("memo", "hopeless")
    assert got["first"] >= 8 and got["second"] == 0


def test_outer_panel_carries_only_mm_for_the_unmoved_side_legend(monkeypatch):
    figure_key = {
        "gid": "fig.legend_0",
        "role": "legend",
        "editable": [
            {"prop": "loc", "value": "center right"},
            {"prop": "loc_anchor", "value": None},
        ],
        "bbox": [0.82, 0.4, 0.16, 0.2],
    }
    m = {
        "size_mm": [100, 50],
        "elements": [
            {"gid": "figure", "role": "figure", "ink_bbox": [0.02, 0.05, 0.98, 0.95]},
            {"gid": "axes_0", "role": "axes", "bbox": [0.1, 0.1, 0.75, 0.8]},
            figure_key,
        ],
    }
    p = quicklayout.Panel(
        "k",
        "s.py",
        [],
        [0, 0, 100, 50],
        lambda _: pytest.fail("no candidate to render"),
        manifest=m,
        size_mm=m["size_mm"],
    )
    request = quicklayout._panel_input("p1", p)
    assert request["edge_clearance_mm"] == [0, 0, 19.5, 0]
    assert "fig.legend" not in json.dumps(request)
    figure_key["editable"][1]["value"] = [0.6, 0.2]
    assert "edge_clearance_mm" not in quicklayout._panel_input("p1", p)
    figure_key["editable"][1]["value"] = None
    figure_key["editable"][0]["value"] = "upper center"
    figure_key["bbox"] = [0.4, 0.02, 0.2, 0.1]
    assert quicklayout._panel_input("p1", p)["edge_clearance_mm"] == [0, 7.5, 0, 0]
    monkeypatch.setattr(
        quicklayout, "legend_issues", lambda _, **kw: [{"legend": "fig.legend_0", "kind": "axes"}]
    )
    assert not quicklayout._fix_legends(p)
