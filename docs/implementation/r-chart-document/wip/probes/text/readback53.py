"""Actual R text order and negative controls on the same facts and unmodified device SVG."""
from pathlib import Path
import os,json,copy,hashlib
from tavotto import chartdoc_r as rd
from tavotto.rchart import Refusal,labels,layers,legend,drawing,svg
base=Path(os.environ["A"])
root=Path(os.environ["folder"])
stage=Path.cwd()
assert Path(rd.__file__).is_relative_to(stage/'src')
ordered=base/'order-tests/rx52-order'
red=base/'order-tests/rx52-hide-red'
def check(p):
    src=(p/'source.svg').read_text(encoding='utf-8')
    stat=json.loads((p/'facts.json').read_bytes())
    found=rd.build(copy.deepcopy(stat),src)
    panel,_=legend.split(src,stat['guides'],source=True)
    marks=svg.landmarks(panel,float('inf'),set())
    full=svg.landmarks(src,float('inf'),set())['texts']
    claimed,other,measurements=labels.split(layers.read(stat),marks)
    rows=[v for item in stat['layers'] if item['geometry']=='labels' for v in item['data']]
    drawn=[v for v in rows if "hidden" not in v]
    assert len(claimed)==len(rows)
    assert [r['text'] for r in drawn]==[m['text'] for m in full[:len(drawn)]]
    actual=len(marks['texts'])-len(other['texts'])
    assert actual==len(drawn)
    correct=[(m,(drawn[i]['ascent'],drawn[i]['descent']) if i<len(drawn) else None) for i,m in enumerate(full)]
    assert correct==measurements[:actual]+[(m,None) for m in full[actual:]]
    assert drawing.display(src,text_metrics=copy.deepcopy(correct))==found['source_marks']
    for variant in [correct[:-1],correct[1:],correct+[correct[-1]],correct[1::-1]+correct[2:],correct[:-2]+correct[:-3:-1]]:
        assert variant!=correct
        try:drawing.display(src,text_metrics=copy.deepcopy(variant))
        except Refusal as e:assert e.reason_code=='r_label_layout'
        else:raise AssertionError((p,'unchecked wrong measurement'))
    return dict(source=hashlib.sha256(src.encode()).hexdigest(),words=[m['text'] for m in full],n=actual,rows=len(rows),counter=5)
record={}
for case in [red,*[ordered/tag for tag in json.loads((ordered/'result.json').read_bytes())]]:
    try:record[case.name]=check(case)
    except (KeyError,TypeError,Refusal) as exc:print('incompatible origin',case.name,repr(exc),flush=True);raise
    print(case.name,record[case.name]['n'],record[case.name]['rows'],flush=True)
    (root/'actual.json').write_text(json.dumps(record,ensure_ascii=False,sort_keys=True),encoding='utf-8')
assert len(record)==7 and sum(r['counter'] for r in record.values())==35
assert record[red.name]['words']==json.loads((red/'outcome.json').read_bytes())['observed']
print("texts",sum(len(r['words']) for r in record.values()),"counterexamples",sum(r['counter'] for r in record.values()),flush=True)
