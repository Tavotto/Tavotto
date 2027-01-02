from pathlib import Path
import json
from tavotto import chartdoc
from tavotto.engine import pool
f=Path(__file__).parent/'grouped'
a=f/'a.json'; src=f/'chart.R'
prior=src.read_bytes()
print('code',chartdoc.__file__,flush=True)
res=chartdoc.open_source(src,a)
print('open',res,flush=True)
if res.get('ok'):
 print('objects',[(e['id'],e['series_id'],e['series_name'],len(e['legend_svg_ids'])) for e in chartdoc.objects(a)],flush=True)
 print('types',[(e['id'],e['kind']) for e in json.loads(a.read_bytes())['chart']['model']['series']],flush=True)
 for name,items in (('wrong',[(0,'marker','D'),(2,'linestyle','--')]),('right',[(0,'linestyle','--'),(2,'marker','D')])):
  dest=f/(name+'.json'); edits=[dict(object='axes_0.lines_'+str(i),prop=prop,value=value) for i,prop,value in items]
  result=chartdoc.edit(a,edits,dest)
  print(name,result.get('ok'),result.get('code'),result.get('reason'),flush=True)
  if result.get('ok'):
   print('records',[(e['object'],e['prop'],e['geometry'],e['writable'],e['reason']) for e in result['records']],flush=True)
   status=chartdoc.copy_status(result['copy']['seq'],wait=120)
   print('copy',status.get('state'),status.get('code'),flush=True)
assert src.read_bytes()==prior
pool.shutdown_all(wait=True)
