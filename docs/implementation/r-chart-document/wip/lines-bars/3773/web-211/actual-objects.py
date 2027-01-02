import json, os, copy, hashlib
from pathlib import Path
from tavotto import app,chartdoc
from tavotto.engine import pool
app.app.config['TESTING']=True
app.CACHE_DIR=Path(os.environ['HOME'])/'app-cache'
app.reset_projects()
root=Path(os.environ["R3DIR"])
output=root/os.environ['TEST_SCOPE']
B='axes_0.barseries_1'
sources={'vertical':root/'leap_combined_d6/month/a.json',
         'horizontal':root/'bar_release_9/pytest/test_reordered_groups_keep_the1/a.json'}
try:
    for orient,path in sources.items():
        original=json.loads(path.read_bytes())
        source=Path(original['source']['path'])
        assert hashlib.sha256(source.read_bytes()).hexdigest()==original['source']['sha256']
        n=len(original["chart"]["model"]["series"][1]["row_order"]["rows"])
        barids=[B+".bar_"+str(i) for i in range(n)]
        hidden=barids[1] if n==3 else barids[0]
        records=[]
        for state,change in [('hidden',(hidden,False)), ('all-hidden',(B,False)), ('restored',(B,True))]:
            doc=copy.deepcopy(original)
            doc["overrides"].append(dict(gid=change[0],prop='visible',value=change[1]))
            name=orient+'-'+state
            updated=output/(name+'.json')
            updated.write_text(json.dumps(doc,ensure_ascii=False))
            selected={obj['id']:obj for obj in chartdoc.objects(updated) if obj['id'].startswith(B)}
            (output/(name+'-objects.json')).write_text(json.dumps(selected,indent=2))
            records.append({k:(it['value'],it['category_index'],it['series_id'])for k,it in selected.items()})
            visible=[] if state=='all-hidden' else [k for k in barids if state!='hidden' or k!=hidden]
            primary=None if state=='all-hidden' else B if len(visible)==1 else visible[0]
            print(name,'group',selected[B]['svg_id'],'visible',selected[B].get('svg_ids'),'bars',[selected[b]['svg_id'] for b in barids],flush=True)
            assert set(selected)==set(barids+[B])
            assert all(selected[k]['svg_id']==(k if k in visible else None) for k in barids)
            assert selected[B]['svg_id']==primary
            if len(visible)>1:assert selected[B]['svg_ids']==visible
        assert records[0]==records[1]==records[2]
        assert hashlib.sha256(source.read_bytes()).hexdigest()==original['source']['sha256']
        print(orient,'id, values, source unchanged',flush=True)
finally:
    pool.shutdown_all(wait=True)
    app.reset_projects()
