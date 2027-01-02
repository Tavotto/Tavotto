"""Re-open only our own local before-images and compare the actual model and drawing."""
from pathlib import Path
import os,hashlib,json
import pytest
from tavotto import chartdoc,chartdoc_r
from tests.test_chartdoc_r import _renderer as _renderer,pytestmark as pytestmark,_ok

@pytest.mark.parametrize('row',[3,5])
def test_preexisting_models_keep_their_column_semantics(tmp_path,row):
    root=Path(os.environ["A"])/"j49baseline"
    candidates=[f for f in root.glob('pytest-*/pytest-0/test*/changed.json') if not f.parent.is_symlink()]
    old,=(doc for doc in candidates if ("barseries_0" in json.loads(doc.read_bytes())["overrides"][0]["gid"])==(row==3))
    previous=old.parent/'opened.json'
    before=json.loads(previous.read_bytes())
    src=Path(before["source"]["path"])
    sig=hashlib.sha256(src.read_bytes()).hexdigest()
    dest=tmp_path/'fresh.json'
    _ok(chartdoc.open_source(src,dest))
    after=json.loads(dest.read_bytes())
    assert sig==hashlib.sha256(src.read_bytes()).hexdigest()
    def pic(model,name):
        target=tmp_path/(name+".svg")
        _ok(chartdoc.render(model,target))
        return target.read_bytes()
    assert pic(previous,'previous')==pic(dest,'current')
    a=before['chart']['model'];b=after['chart']['model']
    diffs=sorted(key for key in set(a)|set(b) if a.get(key)!=b.get(key))
    print('identical rendering',row,'different fields',diffs,'columns marked derived before/after',sorted(a['column_metadata']),sorted(b['column_metadata']),flush=True)
    assert a==b
    assert before['chart']==after['chart']
