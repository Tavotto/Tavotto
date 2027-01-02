"""Independent device test for a synthetic multi-image R6 document and edited scripts."""
import os,io,sys,json,subprocess,time,shutil
from pathlib import Path
from PIL import Image
import numpy as np
from audit19 import doc,adapter,check,tree,digest,save,pool,settled,R_ENV,RUNNER
from judge_overlay20 import inspect_pair
root=Path(os.environ['folder'])
work=root/'批次 04'
work.mkdir()
source=work/'四图 input.R'
files=['one.png','two.png','three.pdf','after.svg']
script=(Path(__file__).parent/os.environ.get("CASE","legendSequence.R")).read_text().strip()
source.write_bytes(script.replace('\n','\r\n').encode())
for file in files:(work/file).write_bytes(("previous "+file).encode())
prior=tree(work)
observer=r'''
a <- commandArgs(TRUE)
suppressPackageStartupMessages(library(ggplot2))
if (a[3]=="warm") suppressPackageStartupMessages({library(Cairo);library(ragg)})
base <- asNamespace("base")
draw <- utils::getS3method("print","ggplot2::ggplot",envir=base)
seen <- list()
capture <- function(x,...) {
   seen[[length(seen)+1L]] <<- list(plot=x,seed=.Random.seed,size=dev.size("in"))
   draw(x,...)
}
registerS3method("print","ggplot2::ggplot",capture,envir=base)
state <- function() list(ggplot2::ggsave,grDevices::dev.off,grDevices::pdf,dev.list(),dev.cur(),
    utils::getS3method("print","ggplot2::ggplot",envir=base))
pdf(NULL,width=6,height=4)
before <- state()
source(a[1],local=new.env(parent=globalenv()),encoding="UTF-8")
stopifnot(identical(state(),before),length(seen)==4L)
writeLines(as.character(c(.Random.seed,runif(29))),file.path(a[2],"tail.txt"))
invisible(dev.off())
for(i in seq_along(seen)){
  item <- seen[[i]]
  write(as.character(item$size),file=file.path(a[2],paste0("size",i,".txt")))
  svglite::svglite(file.path(a[2],paste0("captured",i,".svg")),width=item$size[1],height=item$size[2])
  assign(".Random.seed",item$seed,envir=globalenv())
  draw(item$plot)
  invisible(dev.off())
}
'''
def read(p):return json.loads(p.read_bytes())
def verify_source():
    assert all(digest(work/name)==sig for name,sig in prior.items())
def plot(p,n):return p/('captured'+str(n)+'.svg')
def image(path):
    if path.suffix=='.png':
        return np.asarray(Image.open(path).convert('RGB'))
    if path.suffix=='.pdf':
        a=subprocess.run(['pdftoppm','-singlefile','-r','144',str(path)],capture_output=True,check=True,timeout=70)
        return np.asarray(Image.open(io.BytesIO(a.stdout)).convert('RGB'))
def observe(path,key,warm=False):
    d=root/key;d.mkdir()
    if key=='reference':
        new=d/'original.R';shutil.copyfile(path,new)
        path=new
    p=subprocess.run([RUNNER,'--vanilla','-e',observer,str(path),str(d),'warm' if warm else 'cold'],cwd=d,env=R_ENV,timeout=240,capture_output=True)
    if p.returncode:
        (d/'fail.txt').write_bytes(p.stderr);raise ValueError(('standalone',key,p.returncode))
    if key!='reference':
        folder=path.with_name(path.stem+'_figures')
        assert folder.is_dir(),(key,'device directory')
        for name in files:
            paths=list(folder.rglob(name));assert len(paths)==1,(key,name,len(paths))
            shutil.copyfile(paths[0],d/name)
    print(key,[(d/('size'+str(i)+'.txt')).read_text().split() for i in [1,2,3,4]],flush=True)
    assert (d/'three.pdf').read_bytes().startswith(b'%PDF')
    assert image(d/'one.png').shape[:2]==(480,600)
    assert image(d/'two.png').shape[:2]==(432,756)
    assert image(d/'three.pdf').shape[:2]==(576,864)
    verify_source()
    return d
def choices(path,where):
    dst=root/(where+'-empty.json')
    raw=doc.open_source(path,dst);save(root/(where+'-selection.json'),raw)
    assert raw.get('code')=='r_figure_choice' and not dst.exists(),raw.get('code')
    options=raw['params']['figures']
    print('choice',options,flush=True)
    assert options == [dict(index=i,title='Next' if i==4 else '') for i in range(1,5)]
    assert [x['index'] for x in options]==[1,2,3,4]
    return options
def eq(svg,path):
    assert not adapter.picture_differs(adapter.display(svg.read_text(encoding='utf8')),path.read_bytes())
def offsets(path):
    model=read(path)['chart']['model']
    return [s['point_offsets'] for s in model['series'] if s.get('point_offsets')]
def same_pixels(path,prev,new,idx):
    for i,name in enumerate(files,1):
        if i==4:
            assert digest(prev/name)==digest(new/name),('after svg changed',idx)
            continue
        a,b=image(prev/name),image(new/name)
        delta=np.any(a!=b,axis=2)
        print('change',i,'pixels',int(delta.sum()),flush=True)
        assert (i==idx)==bool(delta.any()),(i,idx,'wrong image changed')
    assert digest(new/'tail.txt')==digest(prev/'tail.txt')
    for i in range(1,5):
        before,after=plot(prev,i),plot(new,i)
        assert (digest(before)!=digest(after))==(i==idx),('captured changes',i,idx)
        if i==idx:eq(after,path/'preview.svg')

from tavotto import chartjob
from xml.etree import ElementTree as ET
from tavotto.rchart import svg
def records(path):
    q=read(path)['chart']
    model=q['model']
    entries=q['binding']['legend'][0]['entries']
    print(path.name,[(k['id'],k['kind']) for k in model['series']],flush=True)
    print('keys',entries,flush=True)
    print('offsets',list(map(len,offsets(path))),flush=True)
    if model['series'][0]['kind']=='bar':
        assert all(e['sample']=='series_style' and len(e['overlay'])==2 for e in entries)
    elif model['series'][0]['kind']=='region':
        assert all(len(e['members'])==2 for e in entries)
    return q
def trial():
    reference=observe(source,'reference')
    options=choices(source,'first')
    verify_source()
    failures=[]
    with chartjob.reusing():
        for idx in (1,2,3,4):
            target=root/('initial'+str(idx)+'.json')
            state=doc.open_source(source,target,figure=idx)
            save(root/('reply'+str(idx)+'.json'),state)
            if not state.get('ok'):
                print('failure',idx,state.get('code'),state.get('params'),flush=True)
                failures.append(idx)
                assert not target.exists()
                continue
            orig=target.with_suffix('.svg')
            check('render',doc.render(target,orig))
            eq(plot(reference,idx),orig)
            print('OK',idx,flush=True)
            if idx<4:records(target)
            verify_source()
    assert not failures, failures
