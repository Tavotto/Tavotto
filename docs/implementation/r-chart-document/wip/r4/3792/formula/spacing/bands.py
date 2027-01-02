"""Compare fixed independent R plots to existing preview without touching write-back."""
from pathlib import Path
import copy,json,os,hashlib
from tavotto import chartdoc,chartdoc_r
q=Path(os.environ["Q"])
folder=q/'bands'
src=q/'math-round-one.tmp'/'test_page_and_axis_titles_keep0'
original=json.loads((src/'a.json').read_bytes())
story=(src/'plot.R').read_bytes()
cases=dict(initial=None,number="x$^{3}$",raised=r"x$^{\mathrm{g}}$",word=r"x$^{\mathrm{m}}$",down="x$_{2}$",plain="Plain title")
def marks(svg):
    return [w for w in chartdoc_r.display(svg.decode()) if w['kind']=="text"]
def group(all):
    return [(t['text'], t['x'],t['y'],t['size']) for t in all if t['y']<60 and t['size']>6]
def delta(a,b):
    result=[]
    for want in a:
        same=[got for got in b if got['text']==want['text'] and abs(got['size']-want['size'])<.05 and got['angle']==want["angle"]]
        if same:
            got=min(same,key=lambda w:abs(w['x']-want['x'])+abs(w['y']-want['y']))
            result.append((want['text'],round(got['x']-want['x'],4),round(got['y']-want['y'],4)))
    return sorted(result,key=lambda row:-max(map(abs,row[1:])))
evidence={}
for name,desired in cases.items():
    doc=copy.deepcopy(original)
    if desired:doc["overrides"]=[dict(gid="fig.texts_0",prop="text",value=desired)]
    preview,_=chartdoc._checked(doc)
    (folder/f"{name}-preview.svg").write_bytes(preview)
    if name=="number":assert preview==(q/'write-before'/'b.svg').read_bytes()
    if name=="initial":assert preview==(src/'a.svg').read_bytes()
    actual=(folder/f"{name}-R.svg").read_bytes()
    wrong=chartdoc_r._compare(chartdoc_r.display(actual.decode()),chartdoc_r.display(preview.decode()))
    r,m=marks(actual),marks(preview)
    difference=delta(r,m)
    evidence[name]=dict(differences=wrong,origin=group(r),preview=group(m),delta=difference)
    print(name,len(wrong),difference[:3],group(r)[:3],group(m)[:3],flush=True)
assert story==(src/'plot.R').read_bytes()
(folder/'results.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=1))
