from io import BytesIO
from xml.etree import ElementTree as ET
from matplotlib.figure import Figure
from matplotlib.backends.backend_svg import FigureCanvasSVG
from tavotto.engine import chartconnections as stroke
print(stroke.__file__,flush=True)
for symbol in ("+","x"):
 for separate in (False,True):
  f=Figure(figsize=(3,3)); out=BytesIO()
  a=f.add_axes((.1,.1,.8,.8)); a.set_axis_off()
  l,=a.plot([1],[1],marker=symbol,markersize=10,color="#0044EE",alpha=.5,markeredgewidth=3,markerfacecolor="none",linestyle="none")
  stroke.set_group_shape(l,dict(shape=symbol,width=1,height=1,offset_y=0,stroke_cap='round',stroke_join='round'))
  if separate: stroke.separate_strokes(l)
  FigureCanvasSVG(f).print_svg(out,metadata={"Date":None})
  print(symbol,separate,[(p.tag.rsplit('}',1)[-1],p.get("d",""),p.get("style")) for p in ET.fromstring(out.getvalue()).iter() if '#0044ee' in p.get('style','')])
