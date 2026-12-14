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
    fig, ax = plt.subplots(figsize=(48 / 25.4, 40 / 25.4))
    x = np.linspace(0, 1, 50)
    ax.plot(x, x ** 2, label="Catalyst, 0.125 per min and more"); ax.plot(x, x, label="Blank")
    ax.set_ylim(0, 1.05); ax.legend(loc="lower right")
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
    fig, ax = plt.subplots(figsize=(48 / 25.4, 40 / 25.4))
    ax.bar(["A", "B", "C"], [3, 5, 4], label="Series one is long"); ax.bar(["A", "B", "C"], [2, 3, 1], label="Second")
    ax.legend(loc="upper right")
    return fig

def logaxis():
    fig, ax = plt.subplots(figsize=(48 / 25.4, 40 / 25.4))
    x = np.logspace(0, 3, 30)
    ax.loglog(x, x ** 1.5, label="Power law fit, long"); ax.loglog(x, x, label="Linear")
    ax.legend(loc="lower right")
    return fig

mode = sys.argv[3]
name = sys.argv[4]
fig = globals()[name]()
r = render_of(fig)
p = ql.Panel(key="k", rel_id="s.py", base=[], box=[0, 0, 48, 40], render=r)
ql._render(p, [])
if mode == "fix":
    before = ql.legend_issues(p.manifest)
    moved = ql._fix_legends(p)
    after = ql.legend_issues(p.manifest)
    cold = r(p.patches)
    hot = {e["gid"]: e.get("bbox") for e in p.manifest["elements"]}
    same = all(hot.get(e["gid"]) == e.get("bbox") for e in cold["manifest"]["elements"])
    print(json.dumps({"before": before, "after": after, "moved": moved, "patches": p.patches, "same": same}))
elif mode == "plan":
    def solver(payload):
        tw = payload["target"]["width_mm"]; gap = payload["target"]["gap_mm"]; w = (tw - gap) / 2
        ops = []
        for i, q in enumerate(payload["panels"]):
            ops += [
                {"op": "panel.place", "ref": q["ref"], "x": i * (w + gap), "y": 0, "w": w, "h": 45},
                {"op": "figure.size", "ref": q["ref"], "w": w, "h": 45},
                {"op": "label.place", "ref": q["ref"], "x": 2 + i * (w + gap), "y": 2},
            ]
        return {"ops": ops}
    fn = globals()[name]
    ps = [ql.Panel(key=f"k{i}", rel_id="s.py", base=[], box=[i * 80, 0, 70, 45], render=render_of(fn())) for i in range(2)]
    try:
        out = ql.plan(ps, [], page={"w": 85, "h": 200, "margin": 0}, target="single", gap_mm=3,
                      profile=profiles.load(), label_pt=8, fix_spec=sys.argv[5] == "spec", solver=solver)
        print(json.dumps({"ok": True, "after": [ql.legend_issues(q.manifest) for q in ps],
                          "patches": [q["patches"] for q in out["panels"]]}))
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
def test_overlapping_legend_is_moved_clear_and_replays_identically(name):
    got = _run("fix", name)
    assert got["before"], "复现图本身就该有图例重叠，否则这条用例什么都没证明"
    assert got["moved"] and got["after"] == []
    assert any(x["prop"] == "loc" for x in got["patches"])
    assert got["same"]  # 热态 == 冷启动全量重放


@needs_worker
def test_unmovable_legend_stays_put_and_check_names_it():
    got = _run("fix", "hopeless")
    assert got["before"] and got["after"], "挪不开的图例不许被硬挪到别处假装解决"
    assert got["same"]  # 试过的候选不成，热态已渲回当前列表


@needs_worker
def test_spec_fix_widening_the_legend_is_caught_and_moved_in_a_real_plan():
    """字号修到规范后图例变宽：整条链路（真 specfix + 真渲染）走完，每张图的最终几何里图例都不压东西。"""
    got = _run("plan", "small", "spec")
    assert got["ok"] is True, got
    assert got["after"] == [[], []]


@needs_worker
def test_a_plan_whose_legend_cannot_be_moved_is_void_and_names_the_figure():
    got = _run("plan", "hopeless", "nospec")
    assert got["ok"] is False and got["code"] == "not_converged"
    assert got["why"] == "legend_overlap"
    assert got["refs"] == ["k0", "k1"]
