"""Two independent public API calls. One carries every edit, one carries just the intended valid changes."""
import hashlib,json,os,subprocess,sys,traceback
from pathlib import Path
from datetime import datetime, UTC
from tavotto import chartdoc,chartdoc_r
from tavotto.engine import pool
os.environ["TAVOTTO_WORKER_PYTHON"]=pool.find_worker_python()
def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def stamp():return datetime.now(UTC).isoformat()
def ok(answer):
    assert answer['ok'],answer.get('code') or answer.get('reason')
    return answer
def draw(doc):
    svg=doc.with_suffix(".svg")
    ok(chartdoc.render(doc,svg))
    return svg.read_bytes()
def settled(result):
    status=chartdoc.copy_status(result["copy"]["seq"],wait=120)
    assert status["state"] in {"ok","refused"},status["state"]
    return status
def items(records):
    return [[r["object"],r["prop"],r["writable"],r["reason"]] for r in records]
def inspect(folder):
    print(folder.name,stamp(),'opening',flush=True)
    source=folder/'figure.R'
    before=digest(source)
    plan=json.loads((folder/'edits.json').read_bytes())
    raw=folder/'open.json'
    all_changes=folder/'all.json'
    kept_changes=folder/'kept.json'
    target=folder/'all.R'
    baseline=folder/'kept.R'
    assert not any(p.exists() for p in [target,baseline,raw])
    ok(chartdoc.open_source(source,raw))
    original=draw(raw)
    settings=plan['allowed']+plan['blocked']
    if settings:
        mixed=folder/'styles.json' if plan['data'] else all_changes
        result=ok(chartdoc.edit(raw,settings,mixed))
        if not plan['blocked']:
            assert settled(result)['state']=='ok'
    if plan['data']:
        result=ok(chartdoc.set_data(mixed if settings else raw,doc_out=all_changes,**plan['data']))
    status=settled(result)
    assert status["state"]=="refused",items(status['records'])
    composite=digest(all_changes)
    shown=draw(all_changes)
    denied=chartdoc.write_copy(all_changes,target)
    assert not denied["ok"] and not target.exists()
    assert denied["records"]==status["records"]
    records=items(status["records"])
    summary={"status":status["state"],"reason":status["code"],"save_code":denied.get("code"),"records":records}
    print(folder.name,stamp(),summary,flush=True)
    count=sum(1 for record in records if record[2])
    assert count==len(plan["allowed"]) and count<len(records)
    assert not target.exists() and digest(all_changes)==composite
    if count:
        allowed=ok(chartdoc.edit(raw,plan['allowed'],kept_changes))
        status2=settled(allowed)
        assert status2["state"]=="ok",status2.get("code")
        expected=draw(kept_changes)
        assert expected!=original
        status3=ok(chartdoc.write_copy(kept_changes,baseline))
        assert status3["records"]==status2["records"]
        summary["allowed_write"]=True
        summary["composite_matches_written"]=(shown==expected)
    assert digest(source)==before and digest(all_changes)==composite
    return summary
root=Path(sys.argv[1])
for name in sys.argv[2:]:
    p=root/name
    outcome={'name':name,'start':stamp()}
    logfile=p/'result.json'
    assert not logfile.exists()
    try:
        outcome.update(inspect(p))
        outcome["result"]="pass"
    except Exception as exc:
        outcome.update(result='fail',why=repr(exc)[:220],location=traceback.format_exc()[-660:])
        print(name,stamp(),'failed',outcome["why"],flush=True)
    outcome["end"]=stamp()
    logfile.write_text(json.dumps(outcome,indent=2))
    print(name,stamp(),outcome["result"],flush=True)
