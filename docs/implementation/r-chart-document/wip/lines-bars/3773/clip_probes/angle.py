import sys
from pathlib import Path
from tavotto import chartdoc_r
from tavotto.engine import chartprofile,svgchart
from tavotto.rchart import text
from tests.test_chart_series import ENGINE
from tavotto.rendercore.svgcheck import strip_matplotlib_doctype
p=Path(__file__).resolve().parent/'angle'
p.mkdir(exist_ok=True)
src=p/'angle.R'
src.write_text('''library(ggplot2)
d <- data.frame(x=c("A","B","C","D"),y=c(1,2,3,4))
p <- ggplot(d,aes(x,y)) + geom_col() + scale_y_continuous(limits=c(0,8)) +
  geom_text(aes(label=paste0("upturn",x),angle=c(0,33,90,-20)), size=4,vjust=-.4,colour="#B24718")
print(p)
''',encoding='utf-8')
if not (p/'source.svg').exists():
 facts=chartdoc_r._run(src,p)
else:
 import json
 facts=json.loads((p/'r.json').read_bytes())
source=(p/'source.svg').read_text()
found=chartdoc_r.build(facts,source)
parts=chartdoc_r._parts(found,ENGINE)
chart=parts['chart']
frame=dict(view_box=[0,0,360,288],w_pt=360,h_pt=288,preserve=None)
for clip in [None,True]:
 for entry in chart['model']['texts']:
  if clip is not None:entry['clip_to_axes']=clip
 view=svgchart.scaffold_fragment(chart['model'],frame,render_profile=chartprofile.NATIVE_PROFILE,patches=parts['overrides'])
 drawing=strip_matplotlib_doctype(view['fragment']).decode()
 (p/f'current-{clip}.svg').write_text(drawing)
 def labels(svg):
  return {n["text"]:n for n in chartdoc_r.display(svg) if n['kind']=='text' and n['text'].startswith('upturn')}
 current=labels(drawing)
 for key,mark in labels(source).items():
  got=text._placed(current[key],mark)
  delta=tuple(round(got[k]-mark[k],4) for k in ('x','y'))
  print(clip,key,mark['angle'],delta,mark['align'],got['align'],mark['size'],got['size'])
