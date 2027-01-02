from pathlib import Path
from xml.etree import ElementTree as ET
from tavotto import chartdoc, chartdoc_r
from tavotto.engine import pool
from tests.test_chartdoc_r_multilayer import _run_copy
import sys, os, json
snapshot = sys.argv[1]
base=Path(os.environ['E'])/'probe-data'/('no-ink-'+snapshot)
base.mkdir(exist_ok=True,parents=True)
source=base/'plot.R'
source.write_text('''library(ggplot2)
d <- data.frame(x=1:2,y=c(3,6))
p <- ggplot(d,aes(x,y)) + geom_point(shape=21,stroke=0,fill=NA,colour="#2B6688",size=4,alpha=.5)
print(p)
''')
original=source.read_bytes()
print('source',chartdoc.__file__,flush=True)
assert snapshot in chartdoc.__file__
def status(label,r):
 print(label,r.get('ok'),r.get('code'),r.get('params'),flush=True)
 if not r.get('ok'): return False
 return True
def inspect(path):
 for p in ET.parse(path).iter():
  if p.tag.split("}")[-1] in ['path','circle','use'] and ('#ba476a' in p.get('style','').lower() or p.tag.endswith('circle')): print(path.name,p.attrib)
try:
 r=chartdoc.open_source(source,base/'a.json')
 if not status("open",r): sys.exit()
 print("original",chartdoc.values(json.loads((base/'a.json').read_bytes()))["axes_0.lines_0"],flush=True)
 status('render original',chartdoc.render(base/'a.json',base/'original.svg'))
 patches=[dict(object='axes_0.lines_0',prop='color',value='#BA476A')]
 result=chartdoc.edit(base/'a.json',patches,base/'b.json')
 if not status('edit',result): sys.exit()
 print('copy',result['copy'],flush=True)
 print("edited",chartdoc.values(json.loads((base/'b.json').read_bytes()))["axes_0.lines_0"],flush=True)
 status('render edit',chartdoc.render(base/'b.json',base/'preview.svg'))
 inspect(base/'preview.svg')
 pending=result['copy'].get('seq')
 if pending is not None:
  preflight=chartdoc.copy_status(pending,wait=120)
  print('preflight',preflight,flush=True)
 saved=chartdoc.write_copy(base/'b.json',base/'copy.R')
 if status('save',saved):
  marks=_run_copy(base,base/'copy.R','stopifnot(length(printed) == 1L)')
  inspect(base/'redrawn.svg')
  print("redrawn differs?",chartdoc_r.picture_differs(marks,(base/'preview.svg').read_bytes()),flush=True)
  if status('open copy',chartdoc.open_source(base/'copy.R',base/'c.json')):
   status('render copy',chartdoc.render(base/'c.json',base/'reopened.svg'))
   print("reopened differs?",chartdoc_r.picture_differs(marks,(base/'reopened.svg').read_bytes()),flush=True)
 else:
  assert not (base/'copy.R').exists()
finally:
 print("source intact?",source.read_bytes()==original,flush=True)
 pool.shutdown_all(wait=True)
