"""在独立的绘图进程验收标题间距、轴限和完整覆盖的冷重放。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tavotto.engine import pool, quicklayout

DRIVER = r"""
import sys,json
sys.path[:0] = sys.argv[1:3]
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import manifest,overrides
from tavotto.engine import layouttitles as titles, layoutframe as frame, quicklayout as q, quicklayoutfig as geom

plt.rcParams.update({"font.size":7,"font.family":"DejaVu Sans","axes.linewidth":.6,
                     "axes.labelpad":4,"axes.labelsize":7})

def session(fig):
    state=overrides.FigState(fig)
    manifest.instrument(state)
    def draw(patches):
        warnings = overrides.apply(state, patches) or []
        assert not warnings,warnings
        return dict(manifest=manifest.build_manifest(state,"S"), warnings=warnings)
    return draw

def field():
    fig=plt.figure(figsize=(81/25.4,61/25.4))
    ax=fig.add_axes([15/81,13/61,60/81,42/61])
    image=ax.imshow(np.arange(100).reshape(10,10),origin="lower",extent=(0,1,0,1),
                    interpolation="nearest",vmin=-2,vmax=100)
    ax.set(xticks=[0,1],yticks=[0,1],xlabel="Position",ylabel="Reading")
    ax.set_aspect("equal",adjustable="box",anchor="C")
    return ax,image,session(fig)

def snapshot(ax,im):
    return (ax.get_xlim(),ax.get_ylim(),ax.get_aspect(),ax.get_xscale(),ax.get_yscale(),
            tuple(ax.get_xticks()),tuple(ax.get_yticks()),im.get_clim(),im.get_cmap().name,
            im.get_array().tolist(),ax.get_xlabel(),ax.get_ylabel(),ax.yaxis.label.get_fontsize())

def positions(m):
    return {e["gid"]:(e.get("bbox"),e.get("auto_labelpad_pt")) for e in m["elements"]}

ax,im,draw=field()
original=draw([])["manifest"]
before=snapshot(ax,im)
found=False
for width in (27.5,28,27,28.5,29):
    size=[width,33.1652]
    base=[dict(gid="figure",prop="size_mm",value=size)]
    panel=q.Panel("k","depth.py",base,[0,0,*size],draw,patches=base.copy())
    q._render(panel,base)
    initial=panel.manifest
    had=q._clashes(initial)
    if frame.propose(initial,q._frame_margins(panel),frame.label_size(8),q.FRAME_PAD_MM):
        continue
    assert q._fit_frame(panel,had,8)
    assert panel.patches==base
    assert q._fit_frame(panel,had,8,compact=True)
    if panel.patches==base:
        continue
    found=True
    break
assert found, (q._frame_margins(panel), [(e["gid"],e.get("auto_labelpad_pt")) for e in initial["elements"] if e.get("role")=="axis_label"])
assert frame.room(q._frame_margins(panel),frame.label_size(8),q.FRAME_PAD_MM,q.BOX_STABLE_MM)
assert frame.data_view(initial)==frame.data_view(panel.manifest)
assert not q._fresh(q._clashes(panel.manifest),had)
assert snapshot(ax,im)==before
hot=positions(panel.manifest)
patches=panel.patches
labels=[(p["gid"],p["value"])for p in patches if p["prop"]=="labelpad"]
assert labels and all(gid in ("axes_0.ylabel","axes_0.xlabel") and value==1.5 for gid,value in labels)
assert {p["prop"]for p in patches}=={"size_mm","position","labelpad"}
assert q._fit_frame(panel,had,8,compact=True)
assert panel.patches==patches
ax2,im2,cold=field()
replay=cold(patches)["manifest"]
assert snapshot(ax2,im2)==before
assert positions(replay)==hot
undo=draw([])["manifest"]
assert positions(undo)==positions(original)
assert ax.yaxis.labelpad==ax.xaxis.labelpad==4.0 and snapshot(ax,im)==before
assert positions(draw(patches)["manifest"])==hot
assert snapshot(ax,im)==before

# 同一个图上保留自定义手摆的标签，区分 4 和会被取整到 4 的自定间距。
fig=plt.figure(figsize=(160/25.4,92/25.4))
for i in range(2):
    a=fig.add_axes([(14+80*i)/160,18/92,54/160,52/92])
    if not i:
        a.imshow(np.arange(80).reshape(8,10),extent=(0,1,0,1),origin="lower")
        a.set_xlabel("Distance",labelpad=4.00001)
    else:
        a.plot([0,1],[0,1])
        a.set_xlabel("Time")
    a.set(xlim=(0,1),ylim=(0,1),xticks=[0,.5,1],yticks=[0,1],ylabel="Signal")
    a.set_title(["(a) Map","(b) Reference"][i],loc="left",fontsize=8)
    if i==1:
        a.yaxis.set_label_coords(-.15,.5)
mixed=session(fig)([])["manifest"]
by_id={e["gid"]:e for e in mixed["elements"]}
assert "auto_labelpad_pt" not in by_id["axes_1.ylabel"]
assert by_id["axes_0.xlabel"]["auto_labelpad_pt"]==4.00001
assert by_id["axes_0.ylabel"]["auto_labelpad_pt"]==4.0
assert frame.label_padding(mixed,[],horizontal=True,vertical=True) is None
analysis=geom.analyze(mixed)
lengths=titles.measure(analysis,mixed,1.5,2)
assert lengths
for m in analysis.mains:
    length,overhang,ticks,center=lengths.bounds[m.gid]
    actual=by_id[m.gid+".title_left"]["bbox"]
    assert abs(length-actual[2]*analysis.size[0])<=.01
    assert 0<overhang<ticks<20
    assert center>5

# 共享刻度时哪怕文字相同、看似可以重新分栏，也不得拆散共享关系。
for share in ("x", "y", "none"):
    fig,axs=plt.subplots(2,2,sharex=share=="x",sharey=share=="y")
    for ax in axs.flat:
        ax.plot([0,1],[0,1])
    measured=session(fig)([])["manifest"]
    flags=[e.get("layout_shared_scale") for e in measured["elements"] if e["role"]=="axes"]
    assert flags==([None]*4 if share=="none" else [True]*4)
print(json.dumps(dict(labels=labels,titles=lengths.bounds)))
"""


def test_real_frame_tightens_default_padding_without_changing_the_authored_plot():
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
    assert out["labels"]
    assert set(out["titles"]) == {"axes_0", "axes_1"}
