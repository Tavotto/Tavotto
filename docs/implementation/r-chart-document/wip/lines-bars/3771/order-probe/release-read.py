from pathlib import Path
import traceback,sys,json,hashlib
import numpy,matplotlib,tavotto
from tavotto import chartbundle,svgcompose,chartrender,svgscene
from tavotto.engine import chartmodel,chartprofile,svgchart
base=Path(__file__).resolve().parent/'releases'
target=base/sys.argv[1]; target.mkdir(exist_ok=True)
engine=dict(tavotto=tavotto.__version__,numpy=numpy.__version__,matplotlib=matplotlib.__version__)
print('source',tavotto.__file__,engine,flush=True)
def draw(model,frame,**kw):
 return {**svgchart.scaffold_fragment(model,frame,**kw),'engine':engine}
def inspect(path):
 key=path.name.split('.bundle.svg')[0]
 raw=path.read_bytes()
 bundle=chartbundle.extract_chart(raw)
 assert bundle.model['engine']['tavotto']==key[:5],key
 assert all('marker_order' not in s for s in bundle.model['series'])
 src=bundle.source_svg
 frame=chartrender.source_frame(src,svgscene.scene_inventory(src))
 def render(archive,edits):
  return chartrender.compose_declared(src,bundle.model,bundle.binding,frame,bundle.render_profile,edits,archive=archive,scaffold=draw)
 plain,result=render(bundle,bundle.overrides)
 chartbundle.verify_replay(bundle,plain)
 assert result['composition']['composed']
 newpatches=[*bundle.overrides,dict(gid='axes_0.lines_1',prop='markersize',value=9)]
 changed,edit=render(None,newpatches)
 assert changed!=plain
 saved=chartbundle.embed_chart(changed,src,bundle.chart,render_profile=bundle.render_profile,overrides=newpatches)
 again=chartbundle.extract_chart(saved)
 restored,_=render(again,again.overrides)
 assert restored==changed and raw==path.read_bytes()
 out={'svg':plain,'fragment.svg':result['fragment'],'model.json':chartmodel.dumps_model(bundle.model).encode(),'edit.svg':changed,'edit-fragment.svg':edit['fragment'],'new.svg':saved}
 for tag,part in out.items():
  name=key+'.'+tag
  (target/name).write_bytes(part)
  if sys.argv[1]!='before': assert (base/'before'/name).read_bytes()==part,(key,tag)
 print('passed',key,'original_bytes',plain==(base/(key+'.svg')).read_bytes(),'fragment_bytes',result['fragment']==(base/(key+'.fragment.svg')).read_bytes(),'size',len(plain),'edited',len(changed),flush=True)
for f in sorted(base.glob('*.bundle.svg')):
 try: inspect(f)
 except Exception as err:
  print('failure',f.name,type(err).__name__,str(err),flush=True)
  traceback.print_exc()
