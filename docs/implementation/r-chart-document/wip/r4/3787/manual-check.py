"""Exercise the public document API, then independently source and draw two R scripts."""
from pathlib import Path
from datetime import datetime, UTC
import sys, os, subprocess, json, traceback
from tavotto import chartdoc,chartdoc_r
from tavotto.engine import pool,rlocate
os.environ["TAVOTTO_WORKER_PYTHON"]=pool.find_worker_python()
BASE=Path(os.environ['E'])/"manual"
def checked(a):
    if not a.get("ok"): raise AssertionError(a)
    return a
def summary(doc):
    js=json.loads(doc.read_bytes())
    return dict(entries=[[entry["label"] for entry in legend["entries"]] for legend in js["chart"]["binding"].get("legend",[])],series=[s["id"] for s in js["chart"]["model"]["series"]])
def inspect(name):
    stamp=datetime.now(UTC)
    where=BASE/name
    print(name,stamp.isoformat(),"opening", flush=True)
    edits,w,h,check=json.loads((where/"edits.json").read_bytes())
    src,a,b,c,copy=map(lambda n:where/n, ("figure.R","original.json","edited.json","reopened.json","copy.R"))
    before=src.read_bytes()
    def drawR(script,output,assertion=""):
        code='''a <- commandArgs(TRUE)
suppressPackageStartupMessages(library(ggplot2))
draw <- utils::getS3method("print","ggplot2::ggplot",envir=asNamespace("base"))
plots <- list()
watch <- function(x, ...) {
  plots[[length(plots)+1L]] <<- x
  draw(x, ...)
}
registerS3method("print","ggplot2::ggplot",watch,envir=asNamespace("base"))
pdf(NULL)
source(a[1],local=new.env(parent=globalenv()),encoding="UTF-8")
invisible(dev.off())
stopifnot(length(plots)==1L)
svglite::svglite(a[2],width=as.numeric(a[3]),height=as.numeric(a[4]))
draw(plots[[1L]])
invisible(dev.off())
obs <- ggplot_build(plots[[1L]])$data
''' + assertion
        output = where/output
        done=subprocess.run([rlocate.find_rscript(),"--vanilla","-e",code,str(script),str(output),str(w),str(h)],cwd=where,timeout=180,capture_output=True)
        assert done.returncode==0, done.stderr[:500]
        return chartdoc_r.display(output.read_text())
    def render(document):
        to=document.with_suffix(".svg")
        checked(chartdoc.render(document,to))
        return to.read_bytes()
    def pending(result):
        status=chartdoc.copy_status(result["copy"]["seq"],wait=120)
        assert status["state"]=="ok", status
    opening=checked(chartdoc.open_source(src,a))
    first=render(a)
    assert not chartdoc_r.picture_differs(drawR(src,"source.svg"),first)
    print(name,"opened",summary(a),flush=True)
    changed=checked(chartdoc.edit(a,edits,b)); pending(changed)
    assert all(r["writable"] for r in changed["records"]),changed["records"]
    current=b
    for i,gid in enumerate(dict.fromkeys(e["object"] for e in edits)):
        reset=where/f"undo-{i}.json"
        status=checked(chartdoc.reset(current,gid,reset))
        current=reset
    pending(status)
    preview=render(b)
    assert first==render(current)!=preview
    checked(chartdoc.write_copy(b,copy))
    redrawn=drawR(copy,"copy.svg",check)
    assert not chartdoc_r.picture_differs(redrawn,preview)
    checked(chartdoc.open_source(copy,c))
    assert not chartdoc_r.picture_differs(redrawn,render(c))
    assert summary(a)==summary(c)
    assert src.read_bytes()==before
    duration=round((datetime.now(UTC)-stamp).total_seconds(),2)
    print(name,duration,"PASS",flush=True)
    return dict(result="pass",opened=summary(a),records=changed["records"],elapsed=duration)
for name in sys.argv[1:] or [p.name for p in sorted(BASE.iterdir()) if p.is_dir()]:
    where=BASE/name
    try:
        answer=inspect(name)
    except Exception as err:
        print(name,"FAIL",repr(err)[:520],flush=True)
        answer=dict(result="fail",error=repr(err),traceback=traceback.format_exc())
    (where/"result.json").write_text(json.dumps(answer,ensure_ascii=False,indent=2))
