from pathlib import Path
import sys,time,json
from tavotto import chartdoc,chartdoc_r as r,chartjob
from tavotto.engine import pool
from tavotto.rchart import legend,layers
print(Path(r.__file__),flush=True)
engine=chartdoc.engine_identity()
for label in sys.argv[1:]:
 folder=Path(__file__).parent/label
 src=folder/'chart.R'
 print('checking',label,flush=True)
 start=time.perf_counter()
 facts=json.loads((folder/'r.json').read_bytes()) if (folder/'r.json').exists() else r._run(src,folder)
 print(label,'R',time.perf_counter()-start,flush=True)
 source=(folder/'source.svg').read_text()
 found=r.build(facts,source)
 print('levels',[[row['level'] for row in layer['data']] for layer in facts['layers']],flush=True)
 print('series',[(s['id'],s['kind'],s['style'].get('color')) for s in found['series']],flush=True)
 print('owners source',[(q.owner,q.kind,q.style) for _,_,l in found['layer_plan'] for q in l],flush=True)
 with chartjob.project() as tmp:
  def render(d):return r._render(tmp,r._parts(d,engine))
  fit=r.calibrate(found,render)
  target=render(fit)
  (folder/'preview.svg').write_text(target)
  raw=r._parts(fit,engine)
  (folder/'model.json').write_text(json.dumps(raw['chart']['model']))
  print('building',time.perf_counter()-start,flush=True)
  left=legend.left_edge(fit)
  plan=fit['layer_plan']
  own={s.gid for _,series,_ in plan for s in series}
  loaded=layers._primitives(plan,target,left,fit['panel'],fit['panel_fill'],own)
  print('owners target',[(q.owner,q.kind,q.style) for q in loaded],flush=True)
  wrong=r.verify(fit,target)
  print('diffs',wrong,flush=True)
  (folder/'diffs.json').write_text(json.dumps(wrong))
 print('time',time.perf_counter()-start,flush=True)
pool.shutdown_all(wait=True)
