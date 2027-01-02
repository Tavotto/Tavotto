from pathlib import Path
import sys,json,hashlib,traceback
import matplotlib,numpy,tavotto
from tavotto import chartbundle,svgcompose
from tavotto.engine import chartmodel,chartprofile
from tests.test_chart_native import setup_chart,native
assert Path(tavotto.__file__).is_relative_to(Path.cwd()/'src')
ver=sys.argv[1];dest=Path(sys.argv[2]); assert ver==tavotto.__version__,(ver,tavotto.__version__)
lock=json.loads(Path('packaging/runtime-lock.json').read_bytes())
assert all((r['packages']['matplotlib'],r['packages']['numpy'])==(matplotlib.__version__,numpy.__version__) for r in lock['targets'].values())
for name in ('points','combo'):
 try:
  src,m,binding,frame=setup_chart()
  m['dataset']['columns'].update(x=[.2,.8],y1=[.2,.8],y2=[.2,.8])
  m['engine']=dict(tavotto=ver,numpy=numpy.__version__,matplotlib=matplotlib.__version__)
  m['data_digest']=chartmodel.digest_of(m['dataset'])
  for i,s in enumerate(m['series']):
   if i==1 or name=='points':
    s.update(kind='scatter')
    s['style'].update(marker='o',markersize=6,alpha=.6)
  chartmodel.validate_model(m)
  edits=[dict(gid='axes_0.lines_1',prop='color',value='#2A633C')]
  view=native(m,frame,edits)
  combined=svgcompose.compose_native_scene(src,binding,view,m)
  assert combined['composition']['composed']
  svg=combined['svg']
  artifact=chartbundle.embed_chart(svg,src,{'model':m,'binding':binding},render_profile=chartprofile.NATIVE_PROFILE,overrides=edits)
  reread=chartbundle.extract_chart(artifact)
  chartbundle.verify_replay(reread,svg)
  key=ver+'-'+name
  for suffix,raw in [('bundle.svg',artifact),('fragment.svg',view['fragment']),('svg',svg)]: (dest/(key+'.'+suffix)).write_bytes(raw)
  print('drawn',key,len(svg),hashlib.sha256(svg).hexdigest()[:14],'bundle',len(artifact),flush=True)
 except Exception as err:
  print('failure',ver,name,type(err),str(err),flush=True);traceback.print_exc()
