import json,os
from pathlib import Path
from tavotto import app,chartdoc,chartdoc_r
from tavotto.engine import pool
from tavotto.rchart import drawing
root=Path(os.environ['R3DIR'])
d=next((root/'bar_release_clip_extra'/'pytest').glob('test_angled_label*0'))
dest=root/os.environ['TEST_SCOPE']
app.app.config['TESTING']=True
app.CACHE_DIR=dest/'app-cache'
app.reset_projects()
raw=(d/'redrawn.svg').read_text()
v=(d/'b.svg').read_text()
direct=drawing.display(raw)
print('without metrics',drawing.compare_svg(direct,v),flush=True)
f,found=chartdoc_r.draft(d/'copy.R')
try:
    (dest/'facts.json').write_text(json.dumps(f))
    source=chartdoc_r.build(f,raw)['source_marks']
    (dest/'measured.json').write_text(json.dumps(source))
    print('independent R SVG measured with actual facts',drawing.compare_svg(source,v))
    assert source==found['source_marks']
    reopened=dest/'reopened.svg'
    assert chartdoc.render(d/'c.json',reopened)['ok']
    print('reopen',drawing.compare_svg(source,reopened.read_text()))
    for m in source:
        if m['kind']=='text' and (m.get('text','').startswith('Height') or m.get('text','') in list('ABCD')):
            print(m)
    assert not chartdoc_r.picture_differs(source,v.encode())
    assert not chartdoc_r.picture_differs(source,reopened.read_bytes())
finally:
    pool.shutdown_all(wait=True)
    app.reset_projects()
