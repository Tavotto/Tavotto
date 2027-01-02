"""End-to-end runner for separate self-authored R scripts. Use only the public document API."""
from pathlib import Path
import json,sys,os,shutil,time,traceback,subprocess,hashlib
import tavotto.app as app
from tavotto import chartdoc,chartdoc_r
from tavotto.engine import pool
from tavotto.rchart import svg
root=Path(__file__).resolve().parent
examples=root/'examples'
target=Path(sys.argv[1]).resolve()
target.mkdir(parents=True,exist_ok=True)
os.environ['TAVOTTO_WORKER_PYTHON']=pool.find_worker_python()
app.app.config["TESTING"]=True
app.CACHE_DIR=target/'workers'
app.reset_projects()
def report(*a):
    print(time.strftime('%T',time.gmtime()),*a,flush=True)
def ok(x,phase):
    if not x.get("ok"):raise ValueError(phase,x.get("code"),x.get("params"),x.get("reason") if not x.get("code") else None)
    return x
def draw(directory,script,file,device):
    # Execute the untouched source and the saved copy separately. No adapter imports or helper functions.
    brush='''a <- commandArgs(TRUE)
svglite::svglite(a[2],width=5,height=4)
source(a[1],encoding="UTF-8",local=new.env(parent=globalenv()))

top <- grid::grid.ls(print=FALSE, recursive=FALSE)$name
if (length(top)==1L) {
  page <- grid::grid.get(top)
  panel <- page$grobs[[which(page$layout$name=="panel")]]
  labels <- Filter(function(g) inherits(g,"text"),panel$children)
  if(length(labels)) {
    ink <- lapply(labels,function(label) {
      grid::pushViewport(grid::viewport(gp=label$gp))
      metrics <- grid::calcStringMetric(as.character(label$label))
      grid::popViewport()
      data.frame(text=label$label,ascent=72*metrics$ascent,descent=72*metrics$descent)
    })
    jsonlite::write_json(do.call(rbind,ink),paste0(a[2],".ink"),digits=NA)
  }
}
invisible(dev.off())
'''
    if script.name == 'copy.R' and not device:
        brush='''a <- commandArgs(TRUE)
suppressPackageStartupMessages(library(ggplot2))
base <- asNamespace("base")
draw <- utils::getS3method("print", "ggplot2::ggplot", envir=base)
printed <- list()
size <- NULL
observe <- function(x, ...) {
  printed[[length(printed)+1L]] <<- x
  size <<- grDevices::dev.size("in")
  draw(x, ...)
}
registerS3method("print","ggplot2::ggplot",observe,envir=base)
grDevices::pdf.options(width=5,height=4)
source(a[1],local=new.env(parent=globalenv()),encoding="UTF-8")
stopifnot(length(printed)==1L,length(size)==2,all(is.finite(size)),all(size>0))
svglite::svglite(a[2],width=size[1],height=size[2])
draw(printed[[1L]])

top <- grid::grid.ls(print=FALSE, recursive=FALSE)$name
if (length(top)==1L) {
  page <- grid::grid.get(top)
  panel <- page$grobs[[which(page$layout$name=="panel")]]
  labels <- Filter(function(g) inherits(g,"text"),panel$children)
  if(length(labels)) {
    ink <- lapply(labels,function(label) {
      grid::pushViewport(grid::viewport(gp=label$gp))
      metrics <- grid::calcStringMetric(as.character(label$label))
      grid::popViewport()
      data.frame(text=label$label,ascent=72*metrics$ascent,descent=72*metrics$descent)
    })
    jsonlite::write_json(do.call(rbind,ink),paste0(a[2],".ink"),digits=NA)
  }
}
invisible(dev.off())
'''
    work=directory/('render-'+file.stem)
    work.mkdir(exist_ok=True)
    cmd=["Rscript","--vanilla",str(script)] if device else ["Rscript","--vanilla","-e",brush,str(script),str(file)]
    p=subprocess.run(cmd,cwd=work,capture_output=True,timeout=420)
    (work/"stderr.log").write_bytes(p.stderr)
    (work/"stdout.log").write_bytes(p.stdout)
    if p.returncode:raise ValueError('independent R',p.returncode)
    if device:
        actual=next((p for p in [(script.parent/(script.stem+"_figures")/"wide.svg"),work/"wide.svg"] if p.is_file()),None)
        assert actual is not None,"missing ggsave result"
        shutil.copyfile(actual,file)
    source=file.read_text()
    metrics=None
    ink=Path(str(file)+".ink")
    if ink.exists():
        entries=json.loads(ink.read_bytes())
        tags=svg.landmarks(source,float("inf"),())["texts"]
        assert entries and [e["text"] for e in entries]==[m["text"] for m in tags[:len(entries)]]
        metrics=[(mark,(entries[i]["ascent"],entries[i]["descent"]) if i<len(entries) else None) for i,mark in enumerate(tags)]
    return chartdoc_r.display(source,text_metrics=metrics)
def run(name,folder,row):
    report(name,"start")
    source=examples/name/"figure.R"
    original=source.read_bytes()
    row.update(original_sha256=hashlib.sha256(original).hexdigest())
    spec=json.loads((source.parent/"spec.json").read_bytes())
    start,edit,copy,again=(folder/k for k in ['open.json','edited.json','copy.R','again.json'])
    earlier=folder/"first-half.json"
    if earlier.exists():
        old=json.loads(earlier.read_bytes())
        assert row['original_sha256']==old['original_sha256'] and old['copy_status']=='ok' and old['name']==name
        assert old['error'].startswith('no element found: line 1, column 0') and not old['ok']
        assert all(x.is_file() for x in (start,edit,copy))
        row.update({k:old[k] for k in ('model','records','copy_status')})
        row.update(first_seconds=old["seconds"])
        report(name,"resuming independent redraw of the saved copy")
    else:
        first=chartdoc.open_source(source,start)
        if spec["refuse"]:
            row.update(refusal=first.get("code"))
            assert not first['ok'] and first['code']==spec["refuse"] and not list(folder.iterdir())
            assert source.read_bytes()==original
            assert set(source.parent.iterdir())=={source,source.parent/'spec.json'}
            return
        ok(first,"open")
        doc=json.loads(start.read_bytes())
        row.update(model=[s["kind"] for s in doc['chart']['model']['series']])
        report(name,'opened',row['model'])
        edits=[dict(object=gid,prop=prop,value=value) for gid,prop,value in spec['commands']]
        if name=="q-1":
            before=chartdoc.values(doc)["fig.texts_0"]["fontsize"]
            edits[-1]['value']=2*before
            row.update(before_title=before,after_title=2*before)
        changed=ok(chartdoc.edit(start,edits,edit),"edit")
        row.update(records=[(r['object'],r['prop'],r.get('writable'),r.get("reason"))for r in changed['records']])
        assert all(r["writable"]for r in changed["records"]),row["records"]
        report(name,"edited",len(changed["records"]))
        status=chartdoc.copy_status(changed['copy']["seq"],wait=800)
        row.update(copy_status=status.get("state"))
        if status["state"]!="ok":raise ValueError('status',status.get("code"),status.get("params"),status.get("state"))
        report(name,'copy verified')
        ok(chartdoc.write_copy(edit,copy),"save")
        assert source.read_bytes()==original and copy.is_file()
        report(name,'saved')
    reference=draw(folder,source,folder/"original.svg",spec['device'])
    updated=draw(folder,copy,folder/"redrawn.svg",spec['device'])
    report(name,'ran both in R')
    ok(chartdoc.open_source(copy,again),"reopen")
    for path,marks,title in ((start,reference,"open"),(edit,updated,"preview"),(again,updated,"reopen")):
        out=folder/(title+".svg")
        ok(chartdoc.render(path,out),title)
        assert not chartdoc_r.picture_differs(marks,out.read_bytes()),title
        row[title]=True
    assert (folder/'open.svg').read_bytes()!=(folder/'preview.svg').read_bytes()
    if name in ("q-1","ink-1","dodge-1","dart-2","word-2"):
        state=edit
        for key,gid in enumerate(dict.fromkeys(i[0] for i in spec["commands"])):
            undone=folder/f"reset-{key}.json"
            result=ok(chartdoc.reset(state,gid,undone),"reset")
            state=undone
        check=chartdoc.copy_status(result["copy"]["seq"],wait=800)
        assert check["state"]=="ok",check
        ok(chartdoc.render(state,folder/"undo.svg"),"undo")
        assert (folder/"undo.svg").read_bytes()==(folder/"open.svg").read_bytes()
        row.update(undone=True)
    assert source.read_bytes()==original
    assert set(source.parent.iterdir())=={source,source.parent/'spec.json'}
    assert hashlib.sha256(source.read_bytes()).hexdigest()==row['original_sha256']
    row.update(marks=(len(reference),len(updated)))
names=sys.argv[2:] or sorted(d.name for d in examples.iterdir() if (d/'spec.json').exists())
for name in names:
    folder=target/name
    if (target/(name+'.json')).exists():continue
    if folder.exists():
        assert not list(folder.iterdir()) or (folder/"first-half.json").is_file()
    else: folder.mkdir()
    started=time.perf_counter()
    row=dict(name=name)
    try:
        run(name,folder,row)
        row.update(ok=True)
    except Exception as exc:
        row.update(ok=False,error=str(exc))
        source=examples/name/"figure.R"
        row.update(preserved=hashlib.sha256(source.read_bytes()).hexdigest()==row.get("original_sha256"))
        row.update(residual=sorted(f.name for f in source.parent.iterdir()))
        traceback.print_exc()
    finally:
        row.update(seconds=round(time.perf_counter()-started,3))
        (target/(name+'.json')).write_text(json.dumps(row,ensure_ascii=False,indent=2))
        report(name,"PASS" if row['ok'] else "FAIL",row['seconds'])
        app.reset_projects()
