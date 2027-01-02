import json, os, copy, hashlib
from pathlib import Path
from tavotto import app,chartdoc
from tavotto.engine import pool
app.app.config['TESTING']=True
app.CACHE_DIR=Path(os.environ['HOME'])/'app-cache'
app.reset_projects()
root=Path(os.environ["R3DIR"])
output=Path(__file__).resolve().parent/"web"
B='axes_0.barseries_1'
sources={'vertical':root/'leap_combined_d6/month/a.json',
         'horizontal':root/'bar_release_9/pytest/test_reordered_groups_keep_the1/a.json'}
try:
    for orient,path in sources.items():
        original=json.loads(path.read_bytes())
        source=Path(original['source']['path'])
        assert hashlib.sha256(source.read_bytes()).hexdigest()==original['source']['sha256']
        n=len(original["chart"]["model"]["series"][1]["row_order"]["rows"])
        for state in ["individual","individual-colour","all-hidden"]:
            doc=copy.deepcopy(original)
            hidden=None
            if "individual" in state:
                doc["overrides"].append(dict(gid=B+".bar_0",prop="facecolor",value="#7F4CA1"))
            if state=="all-hidden":
                doc["overrides"].append(dict(gid=B,prop="visible",value=False))
            elif "hidden" in state:
                hidden=B+".bar_"+("1" if n==3 else "0")
                doc["overrides"].append(dict(gid=hidden,prop="visible",value=False))
            if "colour" in state:
                doc["overrides"].append(dict(gid=B,prop="facecolor",value="#AB4C39"))
            name=orient+"-"+state
            svg,result=chartdoc._checked(doc)
            if state=="full":assert svg==path.with_suffix(".svg").read_bytes()
            m=result["manifest"]
            print("members",{key:member for key,member in result["svg_members"].items() if key.startswith(B)},flush=True)
            print("style targets",m["svg_targets"][B],flush=True)
            try:
                objects=chartdoc._objects(doc,svg,result)
                obj=next(o for o in objects if o["id"]==B)
                print(name,"chartdoc objects",obj,flush=True)
            except Exception as exc:
                print(name,"chartdoc objects error",repr(exc),flush=True)
            if state=="all-hidden":continue
            ids=[B+f".bar_{i}" for i in range(n) if B+f".bar_{i}"!=hidden]
            target=m["svg_targets"][B]
            assert target["style"] in (ids,[B]), target
            lg=next(e for e in m["elements"] if e.get("legend_entry",{}).get('source_gid')==B)
            print(name,'target:',target,'legend key:',lg['gid'],'group:',[(e['gid'],e.get('role'),e.get('bbox')) for e in m['elements'] if e['gid'].startswith(B)],flush=True)
            pack=dict(manifest=m,svg=svg.decode(),overrides=doc['overrides'],ids=ids,hidden=hidden,series=B,legend=lg['gid'],name=name)
            (output/(name+'.json')).write_text(json.dumps(pack,ensure_ascii=False))
finally:
    pool.shutdown_all(wait=True)
    app.reset_projects()
