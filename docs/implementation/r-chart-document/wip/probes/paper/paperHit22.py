"""Unmodified public/native composition and web hit tester, four sides and corners."""
import json,sys,os,hashlib
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from tests.test_chart_offpage import _chart,_centres,_prior,_POINTS
from tests.test_chart_native import setup_chart,element,native
from tavotto.svgcompose import compose_native_scene
from tavotto.engine import svgchart
assert Path(svgchart.__file__).resolve().is_relative_to(Path.cwd()/'src')
S,_,B,F=setup_chart()
entries=[]
far=[(-.55,-.55),(.3,-.55),(1.35,-.55),(1.35,.4),(1.35,1.55),(.31,1.55),(-.55,1.55),(-.55,.44)]
margin=[(-.05,.48),(.7,-.05),(1.05,.71),(.72,1.05)]
one=[(.5,.5),(.4,.3)]
def study(points,key,sz):
 x,y=zip(*points);model,frame=_chart(list(x),list(y))
 model['series'][1]['style']['markersize']=sz
 result=native(model,frame);old=_prior(model,frame)
 svg=compose_native_scene(S,B,result,model)
 was=compose_native_scene(S,B,old,model)
 assert svg['composition']['composed'] and was['composition']['composed']
 assert len(_centres(result))==len(points)
 meta=element(svg,_POINTS)
 probes=[[(10+80*u)/100,(90-80*v)/100] for u,v in far+margin+one]
 data={'m':svg['manifest'],'old':was['manifest'],'key':key,'size':sz,'clip':(meta.get('geometry') or {}).get('clip'),'total':len(points),'probes':probes}
 entries.append(data)
 print(key,sz,len(points),meta.get('bbox'),data['clip'],meta==element(was,_POINTS),flush=True)
for sz in (3,12):
 study(far+margin+one,'mixed',sz)
 study(far,'outside',sz)
 study(far*60+one,'dense',sz)
 study(far*64+one,'over',sz)
 study(far*64,'outer-oversize',sz)
Path(os.environ['folder'],'hits.json').write_text(json.dumps(entries))
