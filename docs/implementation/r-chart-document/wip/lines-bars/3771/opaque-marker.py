from pathlib import Path
from xml.etree import ElementTree as ET
from PIL import Image
from tavotto import chartdoc,chartdoc_r
from tavotto.engine import pool
from tests.test_chartdoc_r_multilayer import _run_copy
import sys,os,subprocess,traceback
base=Path(os.environ['E'])/'probe-data'/'opaque-cross'
base.mkdir(exist_ok=True,parents=True)
source=base/'plot.R'
source.write_text('''library(ggplot2)
d <- data.frame(x=1:2, y=1:2)
p <- ggplot(d,aes(x,y)) + geom_point(shape=3,colour="#0044EE",alpha=1,size=12,stroke=3)
print(p)
''')
original=source.read_bytes()
print('source',chartdoc.__file__,flush=True)
assert 'final-48464a186' in chartdoc.__file__
def ok(r):
 assert r['ok'],(r.get('code'),r.get('params'))
 return r
def pixels(path):
 png=path.with_suffix('.png')
 subprocess.run(['rsvg-convert','--width','360','--height','288',str(path),'-o',str(png)],check=True,timeout=120)
 im=Image.open(png).convert('RGB')
 return [im.getpixel(xy) for xy in [(55,244),(340,17)]]
def check_paths(path):
 paths=[p for p in ET.parse(path).findall(".//{*}path") if "stroke: #0044ee" in p.get("style","")]
 return [(p.get("d").count("M"),p.get("d").count("L")) for p in paths]
def edit(name,shape):
 d=base/name; d.mkdir(exist_ok=True)
 patches=([dict(prop="marker",value="x")] if shape==4 else [])+[dict(prop="alpha",value=.5)]
 result=ok(chartdoc.edit(base/'a.json',[dict(p,object='axes_0.lines_0') for p in patches],d/'b.json'))
 ok(chartdoc.render(d/'b.json',d/'preview.svg'))
 p=check_paths(d/'preview.svg')
 center=pixels(d/'preview.svg')
 print(name,'preview',p,center,flush=True)
 status=chartdoc.copy_status(result['copy']['seq'],wait=120)
 print(name,'preflight',status.get('state'),status.get('code'),flush=True)
 assert status['state']=='ok' and p==[(1,1)]*4
 ok(chartdoc.write_copy(d/'b.json',d/'copy.R'))
 marks=_run_copy(d,d/'copy.R',f'''layer <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(all(layer$shape == {shape}), all(layer$alpha == .5))''')
 redrawn=pixels(d/'redrawn.svg')
 print(name,'real R',redrawn,flush=True)
 assert not chartdoc_r.picture_differs(marks,(d/'preview.svg').read_bytes())
 ok(chartdoc.open_source(d/'copy.R',d/'c.json'))
 ok(chartdoc.render(d/'c.json',d/'reopened.svg'))
 reopened=pixels(d/'reopened.svg')
 print(name,'reopened',reopened,flush=True)
 assert not chartdoc_r.picture_differs(marks,(d/'reopened.svg').read_bytes())
 assert redrawn==center==reopened and source.read_bytes()==original
 return True
try:
 ok(chartdoc.open_source(source,base/'a.json'))
 ok(chartdoc.render(base/'a.json',base/'origin.svg'))
 print('original',check_paths(base/'origin.svg'),pixels(base/'origin.svg'),flush=True)
 successes=0
 for name,shape in [('alpha_only',3),('shape_and_alpha',4)]:
  try: successes += edit(name,shape)
  except Exception: traceback.print_exc()
 assert successes==2
finally:
 pool.shutdown_all(wait=True)
