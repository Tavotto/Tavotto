from pathlib import Path
from tavotto import chartdoc,chartdoc_r
from tavotto.engine import pool
from tavotto.rchart import drawing
import json,os
base=Path(os.environ['E'])/'probe-data'/'outline-three'
source=base/'estimate.R'; copy=base/'copy.R'
original=source.read_bytes(); written=copy.read_bytes()
try:
 r=chartdoc.open_source(copy,base/'c.json')
 print('reopen',r.get('ok'),r.get('code'));assert r['ok']
 for stem in ('a','b','c','undo-1'):
  r=chartdoc.render(base/(stem+'.json'),base/(stem+'.svg'))
  print('render',stem,r.get('ok'),r.get('code'));assert r['ok']
 for stem in ('a','b','redrawn','c','undo-1'):
  ink=drawing.segments((base/(stem+'.svg')).read_text(),float('inf'))
  colours={k:[round(item[-1],2) for item in ink if item[0]==k] for k in ('#283950','#15745E')}
  print(stem,colours)
  expected=4 if stem in ('b','redrawn','c') else 0
  assert len(colours['#15745E'])==expected
  assert len(colours['#283950'])==12-expected
  if expected: assert colours['#15745E']==[2.25]*4
  if stem not in ('a','undo-1'):
   assert '2.25' in (base/(stem+'.svg')).read_text()
 marks=drawing.display((base/'redrawn.svg').read_text())
 for name in ['b','c']:
  print('redraw and',name,'picture diff', chartdoc_r.picture_differs(marks,(base/(name+'.svg')).read_bytes()))
  assert not chartdoc_r.picture_differs(marks,(base/(name+'.svg')).read_bytes())
 print('undo exact',(base/'a.svg').read_bytes()==(base/'undo-1.svg').read_bytes())
 print('reopen exact',(base/'b.svg').read_bytes()==(base/'c.svg').read_bytes())
 assert (base/'a.svg').read_bytes()==(base/'undo-1.svg').read_bytes()
 print('displayed linewidth', [chartdoc.values(json.loads((base/(k+'.json')).read_bytes()))['axes_0.barseries_0.bar_1']['linewidth'] for k in ('b','c')])
finally:
 print('source unchanged',source.read_bytes()==original,'copy unchanged',copy.read_bytes()==written)
 pool.shutdown_all(wait=True)
