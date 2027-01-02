"""Measure the differing strokes on a synthetic grouped R box plot."""
import os,sys,subprocess,json
from pathlib import Path
from audit19 import chartjob,adapter,ENGINE,save,pool,RUNNER,R_ENV
from tavotto.rchart import drawing
root=Path(os.environ['folder'])
code=(Path(__file__).parent/'legendSequence.R').read_text().strip()
d=code[:code.index('p1 <- ')]
layer=code[code.index('p2 <- '):code.index('p3 <- ')]
basic=d+layer+"print(p2)\n"
def debug(key,text=basic,size=(7,4),idx=None):
    home=root/key;home.mkdir()
    path=home/'source.R';path.write_text(text)
    a=subprocess.run([RUNNER,str(adapter._R/'r_chart.R'),str(path),str(home),*map(str,size)],capture_output=True,env=dict(R_ENV,TAVOTTO_SCRIPT_FIGURE=str(idx or '')),cwd=home,timeout=115)
    if a.returncode:
        (home/'problem').write_bytes(a.stderr)
        raise ValueError('script failed',a.returncode)
    facts=json.loads((home/'r.json').read_bytes())
    if facts.get('refuse'):
        print(key,'refusal',facts['refuse'],flush=True)
        return
    draft=adapter.build(facts,(home/'source.svg').read_text())
    save(home/'draft.json',{k:draft[k] for k in ['axes','series','source_segments','source_marks']})
    with chartjob.project() as work:
        def draw(d):
            return adapter._render(work,adapter._parts(d,ENGINE))
        fit=adapter.calibrate(draft,draw)
        view=draw(fit)
    (home/'native.svg').write_text(view)
    save(home/'fit.json',{k:fit[k] for k in ['axes','series','source_segments','source_marks']})
    diff=adapter.verify(fit,view)
    save(home/'result.json',diff)
    print(key,'result',diff,flush=True)
    mine=drawing.segments(view,float('inf'));theirs=fit["source_segments"]
    def alike(a,b):
        return tuple(a[:2])==tuple(b[:2]) and max(abs(x-y) for x,y in zip(a[2:5],b[2:5]))<=drawing.TOLERANCE_PT and abs(a[5]-b[5])<=.1
    def gap(a,b):
        return 9999 if tuple(a[:2])!=tuple(b[:2]) else max(abs(x-y) for x,y in zip(a[2:],b[2:]))
    for label,one,other in [('R',theirs,mine),('Native',mine,theirs)]:
        for a in one:
            if any(alike(a,b) for b in other):continue
            print(key,label,a,'nearest',min(other,key=lambda b:gap(a,b)),flush=True)
    summary=[s for s in fit['series'] if s.get('quartile_box')]
    save(home/'details.json', dict(ours=drawing.display(view),segs=mine,summary=summary))
if __name__=='__main__':
    try:
        with chartjob.reusing():
            if 'original' in sys.argv:debug('full',code,idx=2)
            if 'basic' in sys.argv:debug('basic')
            if 'single' in sys.argv:
                part=layer[:layer.index('  geom_point(')].rstrip().removesuffix('+')+' + theme_bw()'
                debug('plain',d+part+'\nprint(p2)\n')
    finally:pool.shutdown_all(wait=True)
