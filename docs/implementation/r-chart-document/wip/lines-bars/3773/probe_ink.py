import json, pathlib, os, sys, shutil, traceback
Path=pathlib.Path
root=Path(os.environ["R3DIR"])/os.environ["PROBE_DEST"]
root.mkdir(exist_ok=True)
os.environ["TAVOTTO_DATA_DIR"]=str(Path(os.environ['HOME'])/'data')
from tavotto import app, chartdoc, chartdoc_r
app.app.config["TESTING"]=True
app.CACHE_DIR=Path(os.environ['HOME'])/'cache'
app.reset_projects()
source0='''library(ggplot2)
d <- data.frame(arm=c("p","q","r"),v=c(4,-2,3))
p <- ggplot(d,aes(arm,v)) + geom_col() + {}
print(p)
'''
geom='aes(ymin=v-.35,ymax=v+.42)'
cases={
 'alpha': """library(ggplot2)
d <- data.frame(v=c(1,2,2,4,6,1,2,5,5,6),g=rep(c("one","two"),each=5))
p <- ggplot(d, aes(v,fill=g)) + geom_histogram(position="identity",binwidth=2,boundary=0,alpha=.5)
print(p)
""",
 'capped':source0.format(f"geom_errorbar({geom},width=.21)"),
 'uncapped':source0.format(f'geom_linerange({geom},lineend="square",alpha=.6)'),
 'cross':source0.format(f'geom_crossbar({geom},width=.35,fill="white",middle.linewidth=1.4)'),
 'dash':source0.format(f'geom_linerange({geom},linetype="dashed",linewidth=1)'),
 'flipped':source0.format(f'geom_errorbar({geom},width=.15) + coord_flip()'),
 'crossmiss':source0.format(f'geom_crossbar({geom},width=.25)'),
}
cases["nanfill"] = """library(ggplot2)
d <- data.frame(x=rep(letters[1:2],2),y=c(2,3,1,4),g=c("A","A",NA,NA))
p <- ggplot(d, aes(x,y,fill=g)) + geom_col(position="dodge")
print(p)
"""
cases["direct_missing"]=source0.replace("aes(arm,v)) + geom_col()","aes(v,arm)) + geom_col(orientation='y')").format(
 "geom_pointrange(aes(x=c(4,NA_real_,3),xmin=v-.25,xmax=v+.5),orientation='y',shape=21,fill='white',colour='navy',na.rm=TRUE)"
)
cases["shared"]=source0.format(f"geom_pointrange({geom},colour='#274367') + geom_point(aes(y=v/2),colour='#274367',size=2)")
cases["ordered"]=source0.format(f"geom_errorbar({geom},width=.21,lineend='square') + geom_text(aes(y=v/2,label=11:13),size=3,colour='white')")
cases["crossalpha"]=source0.format(f"geom_crossbar({geom},width=.25,alpha=.55,fill='white')")
cases["flippedempty"]=source0.format(f"geom_errorbar({geom},width=.25) + geom_point(aes(y=v-.5),shape=16) + coord_flip()")
cases["maroon"]=source0.format(f"geom_errorbar({geom},width=.25,colour='maroon',linetype='longdash',lineend='round')")
cases["barepoint"]=source0.format("geom_point(aes(y=v-.5),shape=21,fill='gold',size=3)")
realrun, realverify=chartdoc_r._run, chartdoc_r.verify
def keep(script,work,home=''):
 if os.getenv("REPLAY") and (folder/"r.json").exists():
  for f in ("r.json","source.svg"): shutil.copyfile(folder/f,work/f)
  return json.loads((folder/"r.json").read_text())
 try: return realrun(script,work,home)
 finally:
  for f in ("r.json","source.svg"):
   if (work/f).exists():shutil.copyfile(work/f,folder/f)
def verify(fitted,svg):
 (folder/"drawn.svg").write_text(svg)
 (folder/"plan.txt").write_text(str(fitted['layer_plan']))
 (folder/"marks.json").write_text(json.dumps({"source":fitted["source_marks"],"drawn":chartdoc_r.display(svg)},indent=2))
 (folder/"series.json").write_text(json.dumps({"series":fitted["series"],"columns":fitted["dataset"]["columns"],"overrides":fitted["overrides"]},indent=2))
 return realverify(fitted,svg)
chartdoc_r._run=keep
chartdoc_r.verify=verify
for name in sys.argv[1:]:
 folder=root/name
 folder.mkdir(exist_ok=True)
 script=folder/'bars.R'
 script.write_text(cases[name] if name in cases else (root.parent/"observed"/f"{name}.R").read_text())
 try:
  print(name,"begin",flush=True)
  status=chartdoc.open_source(script,folder/"opened.json")
  print(name,status.get("ok"),status.get("code"),repr(status.get("params"))[:680],flush=True)
 except Exception: traceback.print_exc()
app.reset_projects()
