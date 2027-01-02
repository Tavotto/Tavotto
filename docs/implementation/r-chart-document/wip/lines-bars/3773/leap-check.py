"""Check a real leap-day bar chart with labels clipped by the title edge."""
import json, os, subprocess, shutil, time
from datetime import date
from pathlib import Path
from xml.etree import ElementTree as ET
from tavotto import app, chartdoc, chartdoc_r
from tavotto.engine import rlocate

app.app.config["TESTING"] = True
app.CACHE_DIR = Path(os.environ["HOME"])/"app-cache"
app.reset_projects()
root = Path(os.environ["R3DIR"])
dst = root/os.environ["TEST_SCOPE"]/"month"
dst.mkdir(exist_ok=False)
src = dst/"month.R"
shutil.copyfile(root/"leap-month.R",src)
raw=src.read_bytes()
read=lambda f:json.loads(f.read_bytes())
def checked(r):
    print(time.strftime("%H:%M:%S"),str(r)[:520],flush=True)
    assert r.get("ok"), r
    return r
def wait(r):
    state=chartdoc.copy_status(r['copy']['seq'],wait=120)
    print("CHECK",state)
    assert state['state']=='ok'
def redraw(f,name):
    out=dst/(name+".svg")
    subprocess.run([rlocate.find_rscript(),"--vanilla",str(root/"leap-redraw.R"),str(f),str(out),name],cwd=dst,check=True,timeout=120)
    return out
def render(f):
    out=f.with_suffix(".svg")
    checked(chartdoc.render(f,out))
    return out
def ink(f,color):
    node=ET.parse(f).getroot()
    parents={child:p for p in node.iter() for child in p}
    match=[t for t in node.findall(".//{*}text") if color.lower() in t.get("style","").lower()]
    assert len(match)==1
    t=match[0]
    while t is not None:
        if ref:=t.get("clip-path"):
            rect=node.find(f".//*[@id='{ref[5:-1]}']/{{*}}rect")
            if rect is not None:
                return tuple(float(rect.get(k)) for k in ("x","y","width","height"))
        t=parents.get(t)
    raise AssertionError("no label clip")
def compare(truth,view):
    before=chartdoc_r.display(truth.read_text())
    same=not chartdoc_r.picture_differs(before,view.read_bytes())
    print("marks",truth.name,view.name,len(before),same,flush=True)
    assert same
def ranks(f):
    model=read(f)['chart']['model']
    assert [s['row_order']['rows'] for s in model['series']]==[[1,2,4],[0,3,5]]
    assert [t['clip_to_axes'] for t in model['texts'] if 'data_anchor' in t]==[True]*3
def order(view):
    ids=[t.get("id") for t in ET.parse(view).iter() if ".bar_" in t.get("id","")]
    assert ids==[f"axes_0.barseries_{i}.bar_{j}" for i,j in [(1,0),(0,0),(0,1),(1,1),(0,2),(1,2)]],ids
try:
    a,b,c,copy=[dst/n for n in ["a.json","b.json","c.json","copy.R"]]
    original=redraw(src,"original")
    checked(chartdoc.open_source(src,a));ranks(a)
    first=render(a);compare(original,first);order(first)
    day=(date(2024,2,29)-date(1970,1,1)).days+.875
    targets=["axes_0.barseries_1.bar_0","fig.texts_0","fig.texts_2"]
    edits=[dict(object=targets[i],prop=p,value=v) for i,p,v in [
        (0,"facecolor","#773363"),(1,"text","End of month\nReporting"),
        (2,"pos_data",[day,11.98]),(2,"fontsize",17),(2,"color","#983531")]]
    action=checked(chartdoc.edit(a,edits,b))
    (dst/"changes.json").write_text(json.dumps(action,indent=2))
    wait(action)
    assert action['records'][0]['locators']==[dict(category=None,group='Out_25%',row=1)]
    preview=render(b);order(preview)
    checked(chartdoc.write_copy(b,copy))
    changed=redraw(copy,"changed");compare(changed,preview)
    checked(chartdoc.open_source(copy,c));ranks(c)
    reopened=render(c);compare(changed,reopened);order(reopened)
    refs=[ink(view,"#983531") for view in (changed,preview,reopened)]
    print("clip rects",refs)
    assert all(max(row)-min(row)<0.5 for row in zip(*refs))
    current=b
    for i,obj in enumerate(targets):
        undo=dst/f"undo{i}.json"
        last=checked(chartdoc.reset(current,obj,undo))
        current=undo
    wait(last)
    assert render(current).read_bytes()==first.read_bytes()
    print('LEAP DATE CHECK OK',flush=True)
finally:
    assert src.read_bytes()==raw
    app.reset_projects()
