"""实测色条跟随、等比轴的复点与工作进程的回滚。宿主测试进程不导入绘图库。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tavotto.engine import pool, quicklayout

DRIVER = r"""
import sys, json
sys.path[:0] = sys.argv[1:3]
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import manifest, overrides
from tavotto.engine import quicklayout as q, quicklayoutfig as geom

plt.rcParams.update({"font.size": 7, "font.family": "DejaVu Sans"})
q.licensed = lambda: True


def figure(color):
    fig = plt.figure(figsize=(100/25.4, 70/25.4))
    if color:
        ax = fig.add_axes([.01, 19/70, .70, 50/70])
        im = ax.imshow(np.arange(35).reshape(5,7), extent=(0,7,0,5),
                       vmin=-1, vmax=35, interpolation="nearest")
        ax.set_xlim(7, 0)
        cax = fig.add_axes([.78, 19/70, .03, 50/70])
        fig.colorbar(im, cax=cax, ticks=[0, 15, 30])
    else:
        ax = fig.add_axes([.15, .15, .7, .7])
        ax.plot([0,1],[0,1],color="black")
    ax.set(xticks=[], yticks=[])
    state = overrides.FigState(fig)
    manifest.instrument(state)
    def render(patches):
        warnings = overrides.apply(state, patches) or []
        return dict(manifest=manifest.build_manifest(state, "S"), warnings=warnings)
    return fig, render


def science(fig):
    a, b = fig.axes
    im = a.images[0]
    return (a.get_xlim(), a.get_ylim(), a.get_aspect(), im.get_clim(), im.get_cmap().name,
            im.get_array().tolist(), b.get_yticks().tolist(), b.get_ylim())


def boxes(m):
    return {e["gid"]:e.get("bbox") for e in m["elements"]}


def place(payload):
    ops = []
    for p, y in zip(payload["panels"], (1.5, 73.5)):
        # 宿主只发短号与几何。这个测试用的组件只定好两格，不提议轴位置。
        assert "editable" not in json.dumps(p)
        ref = p["ref"]
        ops.extend([
            dict(op="panel.place", ref=ref, x=1.5, y=y, w=100, h=70),
            dict(op="figure.size", ref=ref, w=100, h=70),
            dict(op="label.place", ref=ref, x=2, y=y+.5),
        ])
    return {"ops": ops}


def no_group(_):
    raise AssertionError("a colorbar does not make a second main axis")


def arrange(bp):
    panels = [q.Panel(key=str(i), rel_id=f"chart{i}.py", base=bp[i],
                      box=[1.5, 1.5 + 72*i, 100,70], render=r)
              for i,r in enumerate((draw, line))]
    out = q.plan(panels, [], page=dict(w=104,h=155,margin=2), target="single",
                 gap_mm=3, label_pt=8, profile={"widths_mm":{"single":104.0}, "severity":{}},
                 fix_spec=False, solver=place, figure_solver=no_group, pro_api=1)
    assert out["ok"]
    assert out["unchanged"] is bool(bp[0])
    assert not q.check(panels,104,3,2,
                       [dict(ref=p["key"], x=p["x"], y=p["y"]) for p in out["labels"]], 8)
    return [p["patches"] for p in out["panels"]], panels[0].manifest, out["labels"]


def by_property(patches):
    # 重设图幅会把 size_mm 移到列表末尾。逐项比较内容，保留重复项和图的顺序。
    return [sorted(lst, key=lambda p:(p["gid"], p["prop"])) for lst in patches]


fig, draw = figure(True)
_, line = figure(False)
source = draw([])["manifest"]
before = science(fig)
old = geom.analyze(source)
assert q._ink(source)[0] * 100 < 3 and q._ink(source)[1] * 70 < 3
patches, hot, labels = arrange([[],[]])
after = geom.analyze(hot)
assert len(after.mains) == 1 and len(after.colorbars) == 1
assert science(fig) == before
assert not q._fresh(q._clashes(hot),q._clashes(source))
again, second, second_labels = arrange(patches)
cold_fig, render = figure(True)
cold = render(patches[0])
assert not cold["warnings"] and science(cold_fig) == before
undo = draw([])
assert not undo["warnings"] and science(fig) == before
redo = draw(patches[0])
assert not redo["warnings"] and science(fig) == before
print(json.dumps({
    "patches":patches[0],
    "heat": [v-u for u,v in zip(old.mains[0].plot, after.mains[0].plot)],
    "bar": [v-u for u,v in zip(old.colorbars[0].rect, after.colorbars[0].rect)],
    "repeat": (by_property(patches) == by_property(again)
               and labels == second_labels and boxes(hot) == boxes(second)),
    "cold": boxes(hot) == boxes(cold["manifest"]),
    "undo": boxes(source) == boxes(undo["manifest"]),
    "redo": boxes(hot) == boxes(redo["manifest"])
},default=float))
"""


def test_colorbar_follows_heatmap_without_changing_data_or_direction():
    try:
        worker = pool.find_worker_python()
    except Exception:
        pytest.skip("no worker python with matplotlib")
    engine = Path(quicklayout.__file__).resolve().parent
    result = subprocess.run(
        [worker, "-c", DRIVER, str(engine), str(engine.parents[1])],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )
    assert result.returncode == 0, result.stderr[-2400:]
    out = json.loads(result.stdout.strip().splitlines()[-1])
    assert all(out[k] for k in ("repeat", "cold", "undo", "redo"))
    assert {(p["gid"], p["prop"]) for p in out["patches"]} == {
        ("figure", "size_mm"),
        ("axes_0", "position"),
        ("axes_1", "position"),
    }
    assert out["bar"] == pytest.approx(out["heat"], abs=0.01)
    x, y, right, bottom = out["heat"]
    assert x == pytest.approx(right, abs=0.01) and y == pytest.approx(bottom, abs=0.01)
    assert y > 2
