"""Edit a real saved bar-and-point copy again, respecting source/group/individual relationships."""
import json,os,sys
from pathlib import Path
from tavotto import app, chartdoc
root=Path(os.environ['R3DIR'])
dest=root/os.environ['TEST_SCOPE']/ 'edits'
dest.mkdir(parents=True)
app.app.config["TESTING"]=True
app.CACHE_DIR=Path(os.environ['HOME'])/'app-cache'
app.reset_projects()
for f in sorted((root/'marker_guard/pytest').glob('popen*/test_a_dodged*0/c.json')):
 label=f.parent.parent.name
 if sys.argv[1:] and label not in sys.argv[1:]: continue
 folder=dest/label
 folder.mkdir()
 src=f.parent/"copy.R"
 orig=(f.read_bytes(),src.read_bytes())
 doc=json.loads(orig[0])
 for which, name, obj, prop, new in [
      ('bar','whole','axes_0.barseries_0','facecolor','#931B57'),
      ('bar','one','axes_0.barseries_0.bar_0','facecolor','#A51BB7'),
      ('point','dot','axes_0.lines_0','color','#324598')]:
  if which not in os.getenv('REPEAT','bar').split(','):continue
  print(label,name,'start',flush=True)
  target = folder/(name+".json")
  edit=chartdoc.edit(f,[dict(object=obj,prop=prop,value=new)],target)
  if not edit['ok']:
   print(name,'edit refused',edit['code'],flush=True);continue
  seq=edit['copy']['seq']
  stat=chartdoc.copy_status(seq,wait=120)
  print(label,name,stat['state'],stat.get('code'),str(stat.get('params'))[:180],flush=True)
  assert orig==(f.read_bytes(),src.read_bytes())
  if stat['state']!='ok':continue
  copy=folder/(name+".R")
  done=chartdoc.write_copy(target,copy)
  print(label,name,'saved',done['ok'],done.get('code'),flush=True)
  if not done['ok']:continue
  reopened=folder/(name+"-reopened.json")
  check=chartdoc.open_source(copy,reopened)
  assert check['ok'],check.get('code')
  picture=folder/(name+"-reopened.svg")
  assert chartdoc.render(reopened,picture)['ok']
  assert orig==(f.read_bytes(),src.read_bytes())
  print(label,name,'reopened ink',picture.read_text().upper().count(new),flush=True)
app.reset_projects()
