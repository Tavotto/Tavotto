import os,sys,json
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
sys.path.insert(0,str(Path.cwd()/"tests"))
from tavotto import chartdoc,chartdoc_r
from tavotto.engine import pool
from tavotto.rchart import drawing
from tests.test_chartdoc_r_multilayer import _round_trip
base=Path(os.environ['E'])/'probe-data'/'outline-three'
base.mkdir(parents=True,exist_ok=True)
src=base/'estimate.R'
src.write_text('''library(ggplot2)
d <- data.frame(site=c("West","North","East"), delta=c(-2.5,4.0,-1.75))
p <- ggplot(d,aes(site,delta)) +
     geom_col(fill="transparent",colour="#283950",width=.68,linewidth=.45) +
     labs(title="Changes by station")
print(p)
''',encoding='utf-8')
original=src.read_bytes()
print('app',chartdoc_r.__file__)
try:
 chart,records=_round_trip(src,[dict(object='axes_0.barseries_0.bar_1',prop=k,value=v) for k,v in [('edgecolor','#15745E'),('linewidth',2.25)]],"""
layer <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(all(layer$colour == c('#283950','#15745E','#283950')))
stopifnot(all(col2rgb(layer$fill,alpha=TRUE)[4,] == 0))
stopifnot(abs(layer$linewidth[2]*ggplot2::.pt*.75-2.25)<1e-6)
""")
 print("records",[(r['prop'],r['writable'],r['reason']) for r in records])
 for stem in ('a','b','redrawn','c','undo-1'):
  ink=drawing.segments((base/(stem+'.svg')).read_text(),float('inf'))
  colours={k:[round(item[-1],2) for item in ink if item[0]==k] for k in ('#283950','#15745E')}
  print(stem,colours)
  expected=4 if stem in ('b','redrawn','c') else 0
  assert len(colours['#15745E'])==expected
  assert len(colours['#283950'])==12-expected
  if expected: assert colours['#15745E']==[2.25]*4
 print('undo exact',(base/'a.svg').read_bytes()==(base/'undo-1.svg').read_bytes())
 print('reopen exact',(base/'b.svg').read_bytes()==(base/'c.svg').read_bytes())
finally:
 print("source exact",src.read_bytes()==original)
 pool.shutdown_all(wait=True)
