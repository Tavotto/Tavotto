"""Replay previously failing handwritten plots with unchanged inputs in separate directories."""
import sys, os, json, shutil, time
from pathlib import Path
from tavotto import app, chartdoc
root=Path(os.environ["R3DIR"])
dest=root/os.environ["TEST_SCOPE"]/"plots"
app.app.config["TESTING"]=True
app.CACHE_DIR=Path(os.environ["HOME"])/"app-cache"
app.reset_projects()
example='''library(ggplot2)
d <- data.frame(a=rep(letters[1:3],each=2), value=c(3,2,5,-1,-3,4), arm=rep(c("g1","g2"),3))
base <- ggplot(d,aes(a,value,fill=arm))+geom_col(position="dodge")
dodge <- position_dodge(.9)
ends <- aes(ymin=value-.35, ymax=value+.35)
p <- base+{}
print(p)
'''
sources={
    'nanx':'probe_grouped','dodged':'probe_grouped','nocap':'probe_grouped',
    'sameface':'probe_shapes','distinctface':'probe_shapes','nopen':'probe_shapes',
    'unfilled':'probe_shapes','transparent':'probe_shapes',
}
new={
    'grouped-error':'geom_errorbar(ends,width=.25,position=dodge)',
    'grouped-colour':'geom_errorbar(aes(ymin=value-.35,ymax=value+.35,colour=arm),width=.25,position=dodge)',
    'grouped-simple':'geom_linerange(ends,position=dodge)',
    'grouped-point':'geom_pointrange(ends,position=dodge)',
    'grouped-21':'geom_pointrange(ends,position=dodge,shape=21)',
    'grouped-cross':'geom_crossbar(ends,width=.25,position=dodge)',
    'cross-fixed':'geom_crossbar(ends,width=.25,fill="#D98221",position=dodge)',
    'point-fixed':'geom_pointrange(ends,position=dodge,fill="black")',
    'no-point-key':'geom_pointrange(ends,position=dodge,show.legend=FALSE)',
}
summary=[]
for name in (sys.argv[1:] or list(sources)+list(new)):
    folder=dest/name
    folder.mkdir(parents=True)
    script=folder/"plot.R"
    output=folder/"document.json"
    raw=(root/"observed"/f"{name}.R").read_bytes() if name in sources else example.format(new[name]).encode()
    script.write_bytes(raw)
    start=time.monotonic()
    print(name,"start",flush=True)
    result=chartdoc.open_source(script,output)
    assert script.read_bytes()==raw
    assert output.exists()==bool(result["ok"])
    assert len(list(folder.iterdir()))==1+int(bool(result["ok"]))
    report=(name,result["ok"],result.get("code"),result.get("params"),round(time.monotonic()-start,2))
    print(str(report)[:350],flush=True)
    summary.append(report)
    (dest/'results.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
app.reset_projects()
