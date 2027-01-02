"""Real open/edit/reset/preflight/save and legacy-document replay."""
import json,sys,os,hashlib,subprocess
from pathlib import Path
from tavotto import chartdoc,chartdoc_r
q=Path(os.environ["Q"])
root=q/'plain-ident'
source=root/'plot.R'
d=root/sys.argv[1]
d.mkdir()
original=source.read_bytes()
print('module',chartdoc_r.__file__,sys.executable,flush=True)
def ok(result):
 print('step',result['ok'],result.get('code'))
 assert result["ok"],str(result)[:280]
 return result
def snapshot(name,doc):
 data=doc.read_bytes()
 model=json.loads(data)
 assert 'math_layout' not in model['chart']['model']
 svg,result=chartdoc._checked(model)
 (d/(name+'.svg')).write_bytes(svg)
 (d/(name+'.manifest')).write_text(json.dumps(result['manifest'],sort_keys=True,ensure_ascii=False,allow_nan=False))
 print(name,"doc",hashlib.sha256(data).hexdigest(),"svg",hashlib.sha256(svg).hexdigest(),flush=True)
 return svg
if sys.argv[1]!="old":
 snapshot('replay',root/'old'/'a.json')
a,b,c,x=d/'a.json',d/'b.json',d/'c.json',d/'undo.json'
ok(chartdoc.open_source(source,a))
before=snapshot('a',a)
entry=dict(object="fig.texts_0",prop="text",value=r'Plain "A" \ note \$x^{2}\$')
result=ok(chartdoc.edit(a,[entry],b))
status=chartdoc.copy_status(result["copy"]["seq"],wait=120)
print('preflight',status['state'])
assert status['state']=='ok'
after=snapshot('b',b)
ok(chartdoc.reset(b,entry['object'],x))
assert before==snapshot('undo',x)
assert before!=after
ok(chartdoc.write_copy(b,d/'copy.R'))
ok(chartdoc.open_source(d/'copy.R',c))
assert after==snapshot('c',c)
assert original==source.read_bytes()
print("same source",flush=True)
