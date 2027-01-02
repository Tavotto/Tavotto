"""Visibility, diagram lettering and key text across both copies."""
from pathlib import Path
import hashlib,json,os
from xml.etree import ElementTree as ET
import pytest
from tavotto import chartdoc
from tests.test_chartdoc_r import _renderer as _renderer,pytestmark as pytestmark
from tests.test_chartdoc_r_multilayer import _round_trip
from tests.test_chartdoc_r_distributions import _continue
root=Path(os.environ["folder"])
case=Path(os.environ["W"])/'hidden53.r'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def words(p):return [v.text for v in ET.fromstring(p.read_bytes()).iter() if v.tag.endswith('}text')]
def states(doc):
    values=chartdoc.values(json.loads(doc.read_bytes()))
    return [values['fig.texts_'+str(i)]['visible'] for i in (1,2)]
def edit(i,show):return dict(object="fig.texts_"+str(i), prop="visible",value=show)
@pytest.mark.parametrize("which",[(2,),(1,),(1,2)],ids=['second','first','both'])
def test_independent_annotation_before_key_and_title(tmp_path,which):
    out=root/('case'+''.join(map(str,which)))
    out.mkdir()
    source=tmp_path/'plot.R'
    source.write_bytes(case.read_bytes())
    assert sha(source)==sha(case)
    show=[i not in which for i in [1,2]]
    flags=','.join('TRUE' if flag else 'FALSE' for flag in show)
    confirm=f"""d <- ggplot_build(printed[[1]])$data
stopifnot(identical(d[[2]]$.tavotto_visible,c({flags})),
          identical(d[[2]]$label,c("Road","Road")),
          identical(d[[2]]$x,c(1.4,3.8)))"""
    document,records=_round_trip(source,[edit(i,False) for i in which],confirm,measure_labels=any(show))
    assert len(records)==len(which) and all(r['writable'] and r['layer']==2 for r in records)
    assert [t["id"] for t in document["chart"]["model"]["texts"]]==["title","l2_label1","l2_label2"]
    assert len(document['chart']['binding']['legend'])==1
    assert states(tmp_path/"c.json")==show
    started=words(tmp_path/'a.svg')
    edited=words(tmp_path/'b.svg')
    assert started.count("Road")==3 and edited.count("Road")==3-len(which)
    assert [t for t in started if t!="Road"]==[t for t in edited if t!="Road"]
    assert {'team','East','West'}<=set(edited)
    assert (tmp_path/'b.svg').read_bytes()==(tmp_path/'c.svg').read_bytes()
    for name in ['a.json','a.svg','b.svg','c.svg','c.json','redrawn.svg','copy.R']:
        (out/name).write_bytes((tmp_path/name).read_bytes())
    _,reopened=_continue(tmp_path/'c.json','show',[edit(i,True) for i in which],measure_labels=True)
    assert all(states(reopened))
    assert words(reopened.with_suffix('.svg'))==started
    assert sha(source)==sha(case)
    assert sha(tmp_path/'show.svg')==sha(reopened.with_suffix('.svg'))
    for name in ['show.svg','show-open.svg','show.R']:
        (out/name).write_bytes((tmp_path/name).read_bytes())
    print("edited",show,sha(tmp_path/'b.svg'),"restored",sha(tmp_path/'a.svg')==sha(tmp_path/'show-open.svg'),flush=True)
