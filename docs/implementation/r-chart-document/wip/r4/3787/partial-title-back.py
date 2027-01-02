"""What happens when a title is reset by either of its available editor handles?"""
from datetime import UTC, datetime
from pathlib import Path
import json, os, hashlib
from tavotto import chartdoc

root=Path(os.environ['E'])
old=root/'manual/upper-harvest/original.json'
out=root/'partial-title'
out.mkdir(exist_ok=False)
legend="axes_0.legend"
source=Path(json.loads(old.read_bytes())['source']['path'])
def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
def verify(result):
    assert result['ok'],result.get('code')
    return result

def measure(name,path,changes):
    print(datetime.now(UTC).isoformat(),name,flush=True)
    new=out/(name+'.json')
    target=out/(name+'.R')
    orig=digest(path)
    result=verify(chartdoc.edit(path,changes,new))
    after=digest(new)
    status=chartdoc.copy_status(result['copy']['seq'],wait=120)
    assert status['state']=='refused',status.get('code')
    answer=chartdoc.write_copy(new,target)
    assert not answer['ok'] and not target.exists()
    assert digest(new)==after and digest(path)==orig
    print(name,'last edit',[(r['object'],r['prop'],r['reason']) for r in result['records']])
    print(name,'status',status['state'],status['code'])
    print(name,'save',[(r['object'],r['prop'],r['before']==r['after'],r['reason']) for r in answer['records']])
    verify(chartdoc.render(new,new.with_suffix('.svg')))
    return new

scripts=digest(source)
before=digest(old)
original=out/'original.svg'
verify(chartdoc.render(old,original))
fields=chartdoc.values(json.loads(old.read_bytes()))
assert fields[legend]['title']==fields[legend+'.title']['text']=='Site'
changed=measure('first',old,[dict(object=legend,prop='title',value='Village')])
assert original.read_bytes()!=changed.with_suffix('.svg').read_bytes()
for name,gid,prop in [('same',legend,'title'),('alias',legend+'.title','text')]:
    back=measure(name,changed,[dict(object=gid,prop=prop,value='Site')])
    assert original.read_bytes()==back.with_suffix('.svg').read_bytes()
    values=chartdoc.values(json.loads(back.read_bytes()))
    assert fields[legend]['title']==values[legend]['title']==values[legend+'.title']['text']
    print(name,'identical restored SVG',digest(back.with_suffix('.svg')))
assert scripts==digest(source) and before==digest(old)
print('all checked',datetime.now(UTC).isoformat())
