import json
import os
import subprocess
import sys
from pathlib import Path
from tavotto import chartdoc as doc, chartdoc_r as r, chartjob
from tavotto.engine import pool, rlocate

assert Path(r.__file__).resolve().is_relative_to(Path.cwd() / 'src')
root = Path(__file__).resolve().parent
phase = sys.argv[1]
os.environ["TAVOTTO_WORKER_PYTHON"] = sys.executable
result = root / phase
result.mkdir(exist_ok=True)
engine=doc.engine_identity()
print("testing",Path.cwd().name,engine,flush=True)
def check(out):
    assert out.get('ok') is True, out.get('code') or 'unexpected error'
    return out
def save(output, name, obj):
    (output/name).write_text(json.dumps(obj,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
def actual(path,out):
    cmd = '''a <- commandArgs(TRUE)
suppressPackageStartupMessages(library(svglite))
svglite(a[2], width = 5, height = 4)
sys.source(a[1], envir = new.env(parent = globalenv()), chdir = TRUE)
invisible(dev.off())
'''
    p=subprocess.run([rlocate.find_rscript(),"--vanilla","-e",cmd,str(path),str(out)],cwd=path.parent,timeout=120,capture_output=True,env=dict(os.environ,LANG='en_US.UTF-8'))
    assert p.returncode==0 and out.stat().st_size>0
def marks(path):
    return r.display(path.read_text(encoding='utf-8'))
def same(a,b):
    difference = r._compare(marks(a), marks(b))
    assert not difference, [d['code'] for d in difference]
def run(src,case,output):
    edits=case['edits']
    size=case['size']
    script=src/'figure.R'
    if size:
        p=subprocess.run([rlocate.find_rscript(),str(r._R/'r_chart.R'),str(script),str(output), *map(str,size)],timeout=120,capture_output=True,env=dict(os.environ,LANG='en_US.UTF-8'))
        assert p.returncode==0
        facts=json.loads((output/'r.json').read_bytes())
        assert facts['page']==dict(width_pt=72*size[0],height_pt=72*size[1])
        found = r.build(facts,(output/'source.svg').read_text(encoding='utf-8'))
        with chartjob.project() as project:
            def draw(d):
                return r._render(project,r._parts(d,engine))
            fitted=r.calibrate(found,draw)
            model=r._parts(fitted,engine)["chart"]["model"]
            save(output,"model.json",model)
            opened=draw(fitted)
            (output/'opened.svg').write_text(opened,encoding='utf-8')
            assert not r.verify(fitted,opened)
        return 'size verified'
    original=output/'opened.json'
    if phase=='compat':
        original=root/'before'/src.name/'opened.json'
        if not original.exists(): return 'no document'
        check(doc.validate(original))
    else:
        opened=doc.open_source(script,original)
        if not opened['ok']:
            assert not original.exists() and not list(output.iterdir())
            assert opened.get('code'), 'missing refusal'
            return opened['code']
    check(doc.render(original,output/'opened.svg'))
    actual(script,output/'original.svg')
    same(output/'original.svg',output/'opened.svg')
    if not edits:
        return 'opened'
    edited=output/'edited.json'
    response=check(doc.edit(original,edits,edited))
    status=doc.copy_status(response['copy']['seq'], wait=120)
    assert status['state'] in ('ok','refused'),status['state']
    save(output,'records.json',response["records"])
    check(doc.render(edited,output/'preview.svg'))
    assert (output/'preview.svg').read_bytes()!=(output/'opened.svg').read_bytes()
    current=edited
    for i, gid in enumerate(dict.fromkeys(e['object'] for e in edits)):
        target=output/f"reset-{i}.json"
        undo=check(doc.reset(current,gid,target))
        current=target
    assert doc.copy_status(undo["copy"]["seq"],wait=120)["state"]=="ok"
    check(doc.render(current,output/'undone.svg'))
    assert (output/'undone.svg').read_bytes()==(output/'opened.svg').read_bytes()
    copied=src/(phase+'.R')
    assert not copied.exists()
    written=doc.write_copy(edited,copied)
    if not written['ok']:
        assert not copied.exists() and status['state']=='refused' and written.get("code","")==status["code"]
        return "save refused " + (status['code'] or "see records")
    assert status['state']=='ok'
    copied_bytes=copied.read_bytes()
    save(output,'copy-records.json',written['records'])
    actual(copied,output/'redrawn.svg')
    same(output/'redrawn.svg',output/'preview.svg')
    again=output/'again.json'
    check(doc.open_source(copied,again))
    check(doc.render(again,output/'again.svg'))
    same(output/'redrawn.svg',output/'again.svg')
    same(output/'preview.svg',output/'again.svg')
    assert copied.read_bytes()==copied_bytes
    return "round trip"
summary={}
try:
    for src in sorted((root/'inputs').iterdir()):
        if len(sys.argv)>2 and src.name[:2] not in sys.argv[2:]:
            continue
        case=json.loads((src/'case.json').read_bytes())
        output=result/src.name
        output.mkdir(exist_ok=True)
        baseline={p.name:p.read_bytes() for p in src.iterdir()}
        try:
            outcome=run(src,case,output)
        except (AssertionError,Exception) as exc:
            outcome="ERROR:"+type(exc).__name__+":"+str(exc)[:120]
            import traceback
            print("exception at",[f.lineno for f in traceback.extract_tb(exc.__traceback__) if f.filename==__file__])
        for name,data in baseline.items():
            assert (src/name).read_bytes()==data
        expected={phase+".R"} if outcome=='round trip' else set()
        assert {p.name for p in src.iterdir()} - set(baseline) == expected
        summary[src.name]=outcome
        print(src.name[:2],outcome,flush=True)
        save(result,'results.json',summary)
finally:
    pool.shutdown_all(wait=True)
print(len(summary),'sources and original data unchanged')
assert not any(code.startswith('ERROR') for code in summary.values())
