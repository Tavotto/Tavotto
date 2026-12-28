"""独立渲染进程：用实际曲线、文字和文字框检查重画、重放与撤销。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tavotto.engine import pool, quicklayout

COMMON = r"""
import sys, json
sys.path[:0] = sys.argv[1:3]
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import manifest, overrides
from tavotto.engine import quicklayout as q

plt.rcParams.update({"font.family":"DejaVu Sans", "xtick.direction":"in","ytick.direction":"in"})
"""
DRIVER = (
    COMMON
    + r"""
def drawing(key, pt):
    fig = plt.figure(figsize=(4, 3))
    ax = fig.add_axes([.20,.21,.72,.60])
    ax.set(xlim=(1,0), ylim=(1,10), yscale="log", xticks=[0,1], yticks=[1,10])
    ax.set_xlabel("Time",fontsize=pt+1)
    ax.set_ylabel("Force",fontsize=pt+1)
    ax.set_title("Sample",fontsize=pt+2)
    # Matplotlib 3.10 displays logarithmic minor labels by default, 3.11 may omit them.
    ax.tick_params(which="both",labelsize=pt)
    x=np.linspace(0,1,301)
    a,=ax.plot(x, 2+3*x,label="film",linewidth=1)
    ax.plot(x, 8.7+0.3*x,label="ref",linewidth=1)
    lg=ax.legend(loc="lower left",ncol=2,fontsize=pt,title="Runs",title_fontsize=pt+1)
    note=ax.text(.50,3.5,"4 ns", fontsize=pt, ha="center",va="center")
    state=overrides.FigState(fig)
    manifest.instrument(state)
    def draw(patches):
        issues=overrides.apply(state,patches)
        assert not issues,issues
        return {"manifest":manifest.build_manifest(state,"S")}
    def snapshot():
        fig.canvas.draw()
        rect=note.get_window_extent(fig.canvas.get_renderer())
        path=a.get_transform().transform_path(a.get_path())
        return dict(hit=path.intersects_bbox(rect,filled=False),
            font=[ax.get_xticklabels()[0].get_fontsize(),ax.xaxis.label.get_fontsize(),
                  ax.title.get_fontsize(),lg.get_title().get_fontsize(),
                  *[t.get_fontsize()for t in lg.get_texts()],note.get_fontsize()],
            raw=(ax.get_xlim(),ax.get_ylim(),ax.get_yscale(),a.get_xdata().tolist(),a.get_ydata().tolist(),
                 tuple(ax.get_position().bounds), note.get_position(),note.get_text()),
            rect=tuple(rect.bounds))
    p=q.Panel(key,"simulation.py",[],[0,0,101.6,76.2],draw)
    q._render(p,[])
    return p,snapshot

a,sa=drawing("a",8)
b,sb=drawing("b",11)
old=sb()
assert old["hit"]
targets=q._match_axis_fonts([a,b],{})
assert set(targets)=={"b"}
q._spec_with_fonts(b,{},targets["b"],q._clashes(b.manifest))
assert sb()["font"]==sa()["font"],(sb()["font"],sa()["font"],b.patches)
assert not q._clear_notes(b)
final=sb()
assert not final["hit"] and final["raw"]==old["raw"]
patches=json.loads(json.dumps(b.patches))
assert len([p for p in patches if p["prop"]=="offset_pt"])==1
q._clear_notes(b)
assert b.patches==patches and sb()==final
c,sc=drawing("b",11)
q._render(c,patches)
assert sc()==final
q._render(b,[])
assert sb()==old
print(json.dumps({"roles":final["font"],"overlap":bool(final["hit"])}))
"""
)


LEGEND = (
    COMMON
    + r"""
def drawing():
    fig=plt.figure(figsize=(4,3))
    ax=fig.add_axes([.18,.17,.75,.73])
    ax.set(xlim=(0,1),ylim=(0,1))
    lines=[ax.plot([0,1],[y,y],linewidth=1,label="Run" if i==0 else "_skip")[0]
           for i,y in enumerate([.087,.5,.913])]
    leg=ax.legend(loc="upper right",fontsize=8,framealpha=1)
    note=ax.text(.9,.24,"Trial",ha="center",va="center")
    state=overrides.FigState(fig)
    manifest.instrument(state)
    def draw(patches):
        issues=overrides.apply(state,patches)
        assert not issues,issues
        return {"manifest":manifest.build_manifest(state,"S")}
    def snapshot():
        fig.canvas.draw()
        box=leg.get_window_extent(fig.canvas.get_renderer())
        inside=ax.bbox.contains(*box.min) and ax.bbox.contains(*box.max)
        covered=any(line.get_transform().transform_path(line.get_path())
                    .intersects_bbox(box,filled=False) for line in lines)
        return tuple(box.bounds),bool(inside),covered,box.overlaps(note.get_window_extent())
    p=q.Panel("b","simulation.py",[],[0,0,101.6,76.2],draw)
    q._render(p,[])
    return p,snapshot

p,see=drawing()
old=see()
gid="axes_0.legend"
assert old[2]
for loc in q.LEGEND_INSIDE:
    q._render(p,[{"gid":gid,"prop":"loc","value":loc}])
    assert see()[2],loc
q._render(p,[])
assert see()==old
calls=[]
render=p.render
def record(patches):
    calls.append(patches)
    return render(patches)
p.render=record
assert q._fix_legends(p) and len(calls)==1,calls
final=see()
assert final[1:] == (True,False,False),final
assert not q._fix_legends(p) and len(calls)==1 and see()==final
patches=json.loads(json.dumps(p.patches))
assert 0 < next(x["value"] for x in patches if x["prop"]=="loc_anchor")[1] < 1
b,see_b=drawing()
q._render(b,patches)
assert see_b()==final,(see_b(),final)
q._render(p,[])
assert see()==old
print(json.dumps({"inside":True,"covered":False}))
"""
)


def _worker(driver):
    try:
        python = pool.find_worker_python()
    except Exception:
        pytest.skip("no worker Python with Matplotlib")
    engine = Path(quicklayout.__file__).resolve().parent
    result = subprocess.run(
        [python, "-c", driver, str(engine), str(engine.parents[1])],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    return json.loads(result.stdout)


def test_real_font_hierarchy_and_clear_note_on_an_inverted_log_plot():
    assert _worker(DRIVER) == {"roles": [8, 9, 10, 9, 8, 8, 8], "overlap": False}


def test_free_legend_fits_existing_slot_when_all_eight_presets_cover_data():
    assert _worker(LEGEND) == {"inside": True, "covered": False}


def test_one_script_coordinates_its_own_axes_and_replays_each_choice():
    from test_quicklayout_figure import IDENTITY_SOLVER

    driver = (
        COMMON
        + IDENTITY_SOLVER
        + r"""
def make():
    fig=plt.figure(figsize=(6,3))
    plots=[]
    for x,pt in ((.1,8),(.60,11)):
        ax=fig.add_axes([x,.20,.32,.55])
        ax.set(xlim=(0,1), ylim=(0,1), xticks=[0,1], yticks=[0,1])
        ax.set_xlabel("Time",fontsize=pt+1)
        ax.set_ylabel("Signal",fontsize=pt+1)
        ax.set_title("Peak",fontsize=pt+2)
        ax.tick_params(labelsize=pt)
        ax.plot([.1,.9],[.2,.7])
        plots.append(ax)
    state=overrides.FigState(fig)
    manifest.instrument(state)
    def draw(patches):
        assert not overrides.apply(state,patches)
        return {"manifest":manifest.build_manifest(state,"S")}
    def fonts():
        return [[a.get_xticklabels()[0].get_fontsize(),a.xaxis.label.get_fontsize(),
                 a.title.get_fontsize()]for a in plots]
    return q.Panel("x","two_axes.py",[],[0,0,152.4,76.2],draw),fonts

q.licensed=lambda: True
config=dict(page={"w":152.4,"h":76.2},target="page",label_pt=8,profile={},solver=solver)
samples=[]
for enabled,fix in [(False,True),(True,False),(True,True)]:
    p,read=make()
    out=q.plan_figure(p,**config,fix_spec=fix,match_axis_text=enabled)
    samples.append(read())
    cold,again=make()
    q._render(cold,json.loads(json.dumps(out["panels"][0]["patches"])))
    assert again()==read()
    q._render(p,[])
    assert read()==[[8,9,10],[11,12,13]],read()
print(json.dumps(samples))
"""
    )
    original = [[8, 9, 10], [11, 12, 13]]
    assert _worker(driver) == [original, original, [[8, 9, 10]] * 2]


def test_legend_row_can_save_height_with_default_spacing_and_replay_it():
    assert _worker(
        COMMON
        + r"""
def drawing():
    fig=plt.figure(figsize=(47.05/25.4,37.37/25.4))
    ax=fig.add_axes([10.63/47.05,10.94/37.37,33.67/47.05,17.61/37.37])
    ax.set(xlim=(0,1),ylim=(0,1),xticks=[0,1],yticks=[0,1])
    x=np.linspace(0,1,51)
    ax.plot(x,.77*np.exp(-3.5*x)+.11,label="Film")
    ax.plot(x,.60*np.exp(-1.8*x)+.11,label="Glass")
    ax.set_title("Decay",fontsize=10)
    ax.legend(loc="upper right",fontsize=9,title="Cell",title_fontsize=10,
              framealpha=1,borderpad=.3,handlelength=1.2)
    state=overrides.FigState(fig)
    manifest.instrument(state)
    def draw(patches):
        issues=overrides.apply(state,patches)
        assert not issues,issues
        return {"manifest":manifest.build_manifest(state,"S")}
    p=q.Panel("b","curves.py",[],[0,0,47.05,37.37],draw)
    q._render(p,[])
    return p

gid="axes_0.legend"
def measure(p):
    e=q._legend_el(p.manifest,gid)
    return (e["bbox"], {x["prop"]:x["value"] for x in e["editable"]})

a=drawing()
source=measure(a)
assert q.legend_issues(a.manifest)
assert q._fix_legends(a,grow=True)
assert measure(a)[1]["ncol"]==1
b=drawing()
assert q._fix_legends(b,grow=True,compact_spacing=True)
after=measure(b)
assert after[1]["ncol"]==2 and after[0][3]<.8*measure(a)[0][3]
assert after[1]["fontsize"]==source[1]["fontsize"]==9
assert not (q._legend_too_wide(b.manifest,gid) or q.legend_issues(b.manifest))
assert not any(x["prop"] in ("columnspacing","ncol","handletextpad")
               for x in q._without_cols(b,gid))
c=drawing()
q._render(c,json.loads(json.dumps(b.patches)))
assert measure(c)==after
q._render(c,[])
assert measure(c)==source
c.base=[{"gid":gid,"prop":"columnspacing","value":2.0}]
assert q._fix_legends(c,grow=True,compact_spacing=True)
assert measure(c)[1]["ncol"]==1 and not c.compact_legends
print(json.dumps(True))
"""
    )
