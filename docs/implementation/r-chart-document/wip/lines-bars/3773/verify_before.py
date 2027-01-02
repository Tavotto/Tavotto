from pathlib import Path
import os, sys, json
os.environ["TAVOTTO_DATA_DIR"]=str(Path(os.environ['HOME'])/'data')
from tavotto import chartdoc, chartdoc_r, app
from tavotto.engine import pool
app.app.config["TESTING"]=True
app.CACHE_DIR=Path(os.environ['HOME'])/'cache'
app.reset_projects()
print(chartdoc_r.__file__, flush=True)
tests=[
 ('neg', 'd <- data.frame(x=letters[1:4],v=c(1,-2,0,-4))\np <- ggplot(d,aes(x,v))+geom_col()'),
 ('negfirst', 'd <- data.frame(x=letters[1:4],v=c(-1,-2,0,4))\np <- ggplot(d,aes(x,v))+geom_col()'),
 ('plain', 'd <- data.frame(x=letters[1:4],v=c(1,2,3,4))\np <- ggplot(d,aes(x,v))+geom_col(fill="forestgreen")'),
 ('dodge', 'd <- data.frame(x=rep(letters[1:2],2),v=c(-1,-2,3,4),g=rep(c("ctrl","treat"),each=2))\np <- ggplot(d,aes(x,v,fill=g))+geom_col(position="dodge")'),
 ('stroke', 'd <- data.frame(x=letters[1:4],v=c(-1,-2,0,4))\np <- ggplot(d,aes(x,v))+geom_col(colour="black",linewidth=1)'),
]
base=Path(sys.argv[1]).absolute()
def case(name,code):
 root=base/name
 root.mkdir(parents=True, exist_ok=True)
 src=root/'plot.R'
 src.write_text('library(ggplot2)\n'+code+'\nprint(p)\n',encoding='utf-8')
 doc=root/'orig.json'
 print(name, chartdoc.open_source(src,doc),flush=True)
 if not doc.is_file(): return
 for j,where in enumerate(["",".bar_0",".bar_1"]):
    edited=root/f'edit{j}.json'
    gid='axes_0.barseries_0'+where
    edit=dict(object=gid,prop="facecolor",value="#2D55AC")
    status=chartdoc.edit(doc,[edit],edited)
    if not status['ok']:
       print("Edit failed", name,gid,status,flush=True)
       continue
    reply=chartdoc.copy_status(status['copy']['seq'], wait=180)
    print(name, gid,"pre",reply.get("state"),reply.get("code"),reply.get("params"),flush=True)
    out=root/f'copy{j}.R'
    copied=chartdoc.write_copy(edited,out)
    print(name, gid,"write",copied["ok"],copied.get("code"),copied.get("params"),flush=True)
    if out.is_file():
       reopened=root/f'reopen{j}.json'
       print(name,gid,"reopen",chartdoc.open_source(out,reopened),flush=True)
       assert chartdoc._looks(json.loads(edited.read_bytes())).keys()==chartdoc._looks(json.loads(reopened.read_bytes())).keys()
    elif copied.get("code")=="r_copy_differs":
       before=json.loads(edited.read_bytes())
       trial=root/f'check{j}.R'
       chartdoc_r.write(before, chartdoc._plan(before), trial)
       got=chartdoc_r.open_source(trial,chartdoc.engine_identity(),str(root))
       after=chartdoc.new_document("r-script",trial,got)
       a,b=chartdoc._looks(before),chartdoc._looks(after)
       mismatch=[(k,a.get(k),b.get(k)) for k in a.keys()|b.keys() if k not in a or k not in b or not chartdoc._same(b[k][1],a[k][1],k[1])]
       print(name,gid,mismatch,flush=True)
for name,code in tests:
  case(name,code)
app.reset_projects()
