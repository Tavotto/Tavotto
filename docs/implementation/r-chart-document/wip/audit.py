"""Run manual, synthetic round trips on an exact source snapshot. No product mocks."""
import argparse, os, sys, shutil, json, subprocess, hashlib, time, traceback
from pathlib import Path
from tavotto import chartdoc as doc, chartdoc_r as adapter, chartjob
from tavotto.engine import pool, rlocate

RUNNER=rlocate.find_rscript()
ROOT=Path(__file__).resolve().parent
ENGINE=doc.engine_identity()
assert Path(adapter.__file__).resolve().is_relative_to(Path.cwd().resolve() / 'src')
assert RUNNER and 'TAVOTTO_WORKER_PYTHON' in os.environ
R_ENV=dict(os.environ,LANG='en_US.UTF-8')
def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def tree(p):
    return {f.relative_to(p).as_posix():digest(f) for f in p.rglob('*') if f.is_file()}
def save(p,data):
    p.write_text(json.dumps(data,ensure_ascii=False,default=str,indent=1),encoding='utf-8')
def check(stage,obj):
    if not obj.get('ok'):
        raise ValueError((stage,obj.get("code"),obj.get("params"),obj.get("reason")))
    return obj
def settled(response):
    # copy_status may return pending before the renderer has finished. Observe
    # the actual verdict even on very busy machines; pending is never success.
    seq=response['copy']['seq']
    count=0
    while True:
        status=doc.copy_status(seq,wait=120)
        if status['state']!='pending':
            return status
        count+=1
        print('copy_status',seq,'pending after',120*count,'seconds',flush=True)
        if count>=10:
            raise TimeoutError('preflight did not settle')
def compare(one,two):
    def read(file):return adapter.display(file.read_text('utf-8'))
    bad=adapter._compare(read(one),read(two))
    if bad:raise ValueError((one.name,two.name,bad[:3]))
def redraw(src,target):
    cmd="""a <- commandArgs(TRUE)
    suppressPackageStartupMessages(library(svglite))
    svglite(a[2], width=5,height=4)
    sys.source(a[1], envir=new.env(parent=globalenv()),chdir=TRUE)
    invisible(dev.off())
    """
    done=subprocess.run([RUNNER,'--vanilla','-e',cmd,str(src),str(target)],cwd=src.parent,capture_output=True,timeout=180,env=R_ENV)
    if done.returncode or not target.is_file() or not target.stat().st_size:
        raise ValueError(('standalone redraw',done.returncode))
def odd_size(src,out,size):
    cmd=[RUNNER,str(adapter._R/'r_chart.R'),str(src),str(out),*map(str,size)]
    p=subprocess.run(cmd,capture_output=True,timeout=180,env=R_ENV)
    assert p.returncode==0
    facts=json.loads((out/'r.json').read_bytes())
    if 'refuse' in facts:raise ValueError(facts['refuse']['code'])
    assert facts['page']==dict(width_pt=72*size[0],height_pt=72*size[1]),facts['page']
    draft=adapter.build(facts,(out/'source.svg').read_text('utf-8'))
    with chartjob.project() as work:
        def draw(d):
            return adapter._render(work,adapter._parts(d,ENGINE))
        fitted=adapter.calibrate(draft,draw)
        opened=draw(fitted)
        (out/'opened.svg').write_text(opened,encoding='utf-8')
        bad=adapter.verify(fitted,opened)
        assert not bad,bad[:3]
    compare(out/'original.svg',out/'opened.svg')
    return 'ok'
def run(inp,out,spec,fast=False):
    case=spec['name']
    opened=out/'opened.json'
    cp=out/'copy.R'
    expected=spec['expected']
    src=inp/'figure.R'
    refs=ROOT/'references'/spec['task']/case
    sh,md=(refs/'hashes').read_text().splitlines()
    assert sh==spec['sha']==digest(src),('changed source',case)
    assert md==hashlib.md5((refs/'original.svg').read_bytes()).hexdigest()
    if spec['size']:
        shutil.copyfile(refs/'original.svg',out/'original.svg')
        return odd_size(src,out,spec['size'])
    state=doc.open_source(src,opened)
    if not state['ok']:
        assert not list(out.iterdir()),'unexpected residue'
        if expected!=state.get('code'):save(out/'failure.json',state)
        return state.get('code') or 'open: no code'
    if expected!='ok':raise ValueError('unexpected success')
    save(out/'open-result.json',state)
    check('render',doc.render(opened,out/'opened.svg'))
    shutil.copyfile(refs/'original.svg',out/'original.svg')
    compare(out/'original.svg',out/'opened.svg')
    if fast or not spec['edits']:return 'ok'
    # Next to the copy, the same relative data should be available.
    for file in inp.iterdir():
        if file.name in ('spec.json','figure.R'):continue
        if file.is_dir(): shutil.copytree(file,out/file.name)
        else: shutil.copy(file,out/file.name)
    extras={k:sha for k,sha in tree(inp).items() if k not in ('figure.R','spec.json')}
    edited=out/'edited.json'
    edits=spec['edits']
    response=doc.edit(opened,edits,edited)
    save(out/'edit-result.json', response)
    check('edit',response)
    status=settled(response)
    save(out/'status.json',status)
    assert status['state'] in ('ok','refused'),status['state']
    assert len(response['records'])==len(edits)
    check('edited-render',doc.render(edited,out/'preview.svg'))
    assert (out/'preview.svg').read_bytes()!=(out/'opened.svg').read_bytes(),'no change in preview'
    current=edited
    for i,g in enumerate(dict.fromkeys(e['object'] for e in edits)):
        reverted=out/('reset-'+str(i)+'.json')
        undo=check('reset',doc.reset(current,g,reverted))
        current=reverted
    assert settled(undo)['state']=='ok','undo plan'
    check('undo-render',doc.render(current,out/'undo.svg'))
    assert (out/'undo.svg').read_bytes()==(out/'opened.svg').read_bytes(),'undo bytes differ'
    assert not cp.exists()
    before=set(tree(out))
    written=doc.write_copy(edited,cp)
    if not written['ok']:
        assert not cp.exists() and before==set(tree(out)),'unwritten copy remains'
        assert status['state']=='refused' and written.get('code')==status.get('code'),('preflight',status['state'],written.get('code'))
        save(out/'copy-result.json',written)
        return 'write:'+str(written.get('code'))
    assert status['state']=='ok','preflight differs from write'
    save(out/'copy-result.json',written)
    assert all(rec['writable'] for rec in written['records']), 'false writable flags'
    assert set(tree(out)) - before=={'copy.R','copy-result.json'}
    copy_bytes=cp.read_bytes()
    redraw(cp,out/'redrawn.svg')
    compare(out/'redrawn.svg',out/'preview.svg')
    again=out/'reopened.json'
    check('reopen',doc.open_source(cp,again))
    check('reopen-render',doc.render(again,out/'reopened.svg'))
    compare(out/'redrawn.svg',out/'reopened.svg')
    compare(out/'preview.svg',out/'reopened.svg')
    assert copy_bytes==cp.read_bytes(),'copy changed on reopen'
    for name,was in extras.items():assert digest(out/name)==was
    return 'ok'

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('task',choices=['r1','r3'])
    ap.add_argument('run_name')
    ap.add_argument('keys',nargs='*')
    ap.add_argument('--fast',action='store_true')
    ap.add_argument('--tee',action='store_true')
    ap.add_argument('--continue-run',action='store_true')
    args=ap.parse_args()
    output=ROOT/'results'/args.run_name
    output.mkdir(parents=True,exist_ok=args.continue_run)
    revision=subprocess.run(['git','rev-parse','HEAD'],text=True,capture_output=True).stdout.strip()
    if not revision:revision='source snapshot'
    meta=output/'run.json'
    info={'revision':revision,'task':args.task,'engine':ENGINE,'fast':args.fast}
    if meta.is_file():
        assert json.loads(meta.read_text())==info
    save(meta,info)
    print(args.run_name,revision,ENGINE,flush=True)
    src=ROOT/'studies'/args.task
    cases=sorted(p for p in src.iterdir() if p.is_dir() and (not args.keys or p.name in args.keys or p.name.split('-')[0] in args.keys))
    if args.keys:
        cases.sort(key=lambda p:min(i for i,k in enumerate(args.keys) if k in (p.name,p.name.split('-')[0])))
    assert cases
    results_file=output/'results.json'
    done=json.loads(results_file.read_text()) if results_file.is_file() else {}
    try:
        for inp in cases:
            case=inp.name
            if case in done:continue
            start=time.monotonic()
            spec=json.loads((inp/'spec.json').read_bytes())
            orig=tree(inp)
            out=output/case
            out.mkdir()
            try:
                outcome=run(inp,out,spec,fast=args.fast)
            except Exception as ex:
                outcome='exception:'+type(ex).__name__+':'+str(ex)[:230]
                (out/'error.txt').write_text(traceback.format_exc(),encoding='utf-8')
            assert orig==tree(inp),'SOURCE OR DATA CHANGED'
            elapsed=round(time.monotonic()-start,1)
            done[case]=dict(outcome=outcome,expected=spec['expected'],elapsed=elapsed,sha=spec['sha'],unchanged=True)
            print(case,outcome,elapsed,flush=True)
            save(results_file,done)
            if args.tee: print(spec['descr'],spec['head'],flush=True)
    finally:
        pool.shutdown_all(wait=True)
    bad=[k for k,st in done.items() if st['outcome']!=st['expected']]
    print(len(done),'checked,',len(bad),'unexpected,',len(done),'source folders unchanged')
    if bad: print('unexpected:',*bad)
    raise SystemExit(int(bool(bad)))
