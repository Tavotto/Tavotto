"""Record complete R text order, panel text order and the result at the two simultaneous-change sites."""
from pathlib import Path
import sys,os,hashlib,copy,json
from tavotto import chartdoc_r as rd
from tavotto.rchart import legend,labels,layers,drawing,svg,Refusal
repo=Path.cwd()
assert Path(rd.__file__).is_relative_to(repo/'src')
root=Path(os.environ['folder'])
assert not (repo/'src/tavotto/rchart/annotations.py').is_file()
def encoded(obj):return json.dumps(obj,ensure_ascii=False,sort_keys=True).encode()
def textseq(marks):return [m['text'] for m in marks]
base="""library(ggplot2)
z <- data.frame(k=c("A","B","C","D"),n=c(2,3,4,5),g=c("n","s","s","n"),note=c("AA","AA",NA,"D"))
p <- ggplot(z,aes(k,n)) + geom_col(aes(fill=g),width=.72) +
     geom_text(aes(label=note),vjust=-.3,colour="#253446",na.rm=TRUE) +
     scale_y_continuous(limits=c(0,7)) + theme_bw()
"""
cases={'right-title':'labs(title="Header")','bottom-title':'labs(title="Header") + theme(legend.position="bottom")',
       'top-caption':'labs(title="Header",subtitle="Local",caption="Footer") + theme(legend.position="top")',
       'left-only':'theme(legend.position="left")','hidden-title':'labs(title="Header") + theme(legend.position="none")',
       'right-only':'theme(legend.position="right")'}
out={}
for key,expr in cases.items():
    d=root/key
    d.mkdir()
    content=base+'p <- p + '+expr+'\nprint(p)\n'
    path=d/'plot.R'
    path.write_text(content,encoding='utf-8')
    facts,src=rd._read(path,'',None)
    assert path.read_text(encoding='utf-8')==content
    (d/'source.svg').write_text(src,encoding='utf-8')
    (d/'facts.json').write_bytes(encoded(facts))
    panel,pieces=legend.split(src,facts['guides'],source=True)
    marks=svg.landmarks(panel,float('inf'),set())
    allmarks=svg.landmarks(src,float('inf'),set())
    claimed,rest,metrics=labels.split(layers.read(facts),marks)
    count=len(claimed)
    assert count==3
    assert metrics is not None
    assert [m for m,v in metrics[:count]]==allmarks['texts'][:count]
    expected=copy.deepcopy(metrics)
    expected.extend((m,None) for m in allmarks['texts'][len(expected):])
    same=allmarks['texts']==[m for m,v in expected]
    try: rd.build(copy.deepcopy(facts),src)
    except Refusal as e:code=e.reason_code
    else:code='ok'
    real_order=metrics[:count]+[(m,None) for m in allmarks['texts'][count:]]
    trace=drawing.display(src,text_metrics=real_order)
    assert trace
    got=textseq(allmarks['texts'])
    why=textseq([m for m,v in expected])
    out[key]=dict(order=got,old_assembly=why,correct_metrics=len(real_order),n=count,ok=same,code=code)
    print(key,len(marks['texts']),len(got),same,code,got[-8:],why[-8:],flush=True)
(root/'result.json').write_bytes(encoded(out))
