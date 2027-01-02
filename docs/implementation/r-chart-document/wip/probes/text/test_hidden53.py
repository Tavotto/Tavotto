from pathlib import Path
import os,hashlib,copy,json
from tavotto import chartdoc,chartdoc_r as rd
from tavotto.rchart import labels,layers,legend,svg,drawing,Refusal
from tests.test_chartdoc_r import _renderer as _renderer,pytestmark as pytestmark
root=Path(os.environ["folder"])
source=Path(os.environ["W"])/"hidden53.r"
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def save(n,item):(root/n).write_text(json.dumps(item,ensure_ascii=False,sort_keys=True),encoding="utf-8")
def test_hidden_panel_word_before_legend_and_title(tmp_path):
    s=tmp_path/'plot.R'
    s.write_bytes(source.read_bytes())
    a,b,c=(tmp_path/n for n in ('a.json','b.json','copy.R'))
    opened=chartdoc.open_source(s,a)
    save('open.json',opened)
    assert opened['ok'],opened
    init=json.loads(a.read_bytes())
    ids=[t['id'] for t in init['chart']['model']['texts']]
    print("ids",ids,flush=True)
    assert ids==['title','l2_label1','l2_label2']
    changed=chartdoc.edit(a,[dict(object='fig.texts_2',prop='visible',value=False)],b)
    assert changed['ok'],changed
    save('changes.json',changed)
    state=chartdoc.copy_status(changed['copy']['seq'],wait=120)
    save('state.json',state)
    print('state',state.get('state'),state.get('code'),state.get('params'),flush=True)
    wr=chartdoc.write_copy(b,c)
    save('write.json',wr)
    print('copy',wr.get('ok'),wr.get('code'),wr.get('params'),flush=True)
    assert sha(s)==sha(source)
    assert not c.exists() or wr['ok']
    item=json.loads(b.read_bytes())
    if not c.exists():rd.write(item,chartdoc._plan(item),c)
    facts,src=rd._read(c,'',None)
    (root/'script.R').write_bytes(c.read_bytes())
    (root/'source.svg').write_text(src,encoding='utf-8')
    save('facts.json',facts)
    panel,pieces=legend.split(src,facts['guides'],source=True)
    marks=svg.landmarks(panel,float('inf'),set())
    allmarks=svg.landmarks(src,float('inf'),set())
    claimed,remaining,metrics=labels.split(layers.read(facts),marks)
    count=len(claimed)
    visible=len(marks["texts"])-len(remaining["texts"])
    assert count==2 and visible==1
    print("rows, written",count,visible,flush=True)
    expected=allmarks['texts']
    merged=metrics[:count]+[(m,None) for m in expected[count:]]
    exact=metrics[:visible]+[(m,None) for m in expected[visible:]]
    to_words=lambda xs:[m['text'] for m,v in xs]
    diagnostic=dict(old=to_words(merged),fixed=to_words(exact),observed=[m["text"] for m in expected])
    print(diagnostic,flush=True)
    assert diagnostic["fixed"]==diagnostic["observed"]
    assert drawing.display(src,text_metrics=copy.deepcopy(exact))
    try:rd.build(copy.deepcopy(facts),src)
    except Refusal as e:diagnostic["reason"]=e.reason_code
    else:diagnostic["reason"]="ok"
    save("outcome.json",diagnostic)
    assert not wr['ok'] and wr['code']=="r_copy_not_reopenable"
    assert diagnostic["reason"]=="r_label_layout"
    assert [m for m,v in merged]!=expected
