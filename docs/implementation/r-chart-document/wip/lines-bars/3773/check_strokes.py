from io import BytesIO
from xml.etree import ElementTree as ET
import matplotlib as mpl
from matplotlib.figure import Figure
from matplotlib.backends.backend_svg import FigureCanvasSVG
from tavotto.engine import chartconnections as strokes

mpl.rcParams["svg.hashsalt"]="check"

def render(alpha,dash,separate,broken=True):
    f=Figure(figsize=(3,3))
    canvas=FigureCanvasSVG(f)
    a=f.add_axes((.1,.1,.8,.8))
    a.set_axis_off()
    nan=float("nan")
    x=[0,1,0]+([nan,0,1] if broken else [])
    l,=a.plot(x,x,color="#003366",lw=3,alpha=alpha,ls="--" if dash else "-")
    if dash:
        strokes.apply_dash_stroke(l,dict(capstyle="butt",patterns={"--":[2,1]}))
    if separate:
        strokes.separate_strokes(l)
    out=BytesIO()
    canvas.print_svg(out,metadata={"Date":None})
    xml=out.getvalue()
    return xml,[p for p in ET.fromstring(xml).findall(".//{*}path") if "stroke: #003366" in p.get("style","")]

for dash in (True,False):
    old,p=render(.5,dash,False)
    assert len(p)==1
    print("before",dash,[(i.get("d"),i.get("style")) for i in p])
    new,p=render(.5,dash,True)
    print("after",dash,[(i.get("d"),i.get("style")) for i in p])
    assert len(p)==2
    assert [i.get("d").count("L") for i in p]==[2,1]
    if dash:assert all("stroke-dasharray: 6,3" in i.get("style") for i in p)
    assert render(1,dash,False)[0]==render(1,dash,True)[0]
    assert render(.5,dash,False,False)[0]==render(.5,dash,True,False)[0]
print("independent subpaths, self-overlap, custom dashes, opaque and unbroken controls passed")
