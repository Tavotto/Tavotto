from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import traceback
import subprocess
from pathlib import Path

import tavotto.app as app
from tavotto import chartdoc, chartdoc_r, chartjob
from tavotto.engine import pool, rlocate
from manual_cases import CASES

base=Path(sys.argv[1])
base.mkdir(parents=True, exist_ok=True)
def check(answer):
    if not answer["ok"]:
        raise RuntimeError(str(answer.get('code') or answer.get('reason')))
    return answer
def wait(answer):
    status = chartdoc.copy_status(answer["copy"]["seq"],wait=180)
    return status['state'], status.get('code') or ''
def raw(source, dest, figure):
    dest.mkdir(exist_ok=True)
    facts = chartdoc_r._run(source,dest,**({'figure':figure} if figure is not None else {}))
    return facts,chartdoc_r.display((dest / 'source.svg').read_text(encoding='utf-8'))
def render(document, dest):
    check(chartdoc.render(document,dest))
    return chartdoc_r.display(dest.read_text(encoding='utf-8'))
def same(actual, expected):
    wrong = chartdoc_r._compare(actual,expected)
    assert not wrong, wrong[:2]
def saved(path):
    return json.loads(path.read_text(encoding="utf-8"))
def selected(source, doc, figure):
    return chartdoc.open_source(source,doc,**({'figure':figure} if figure is not None else {}))
def run(case, info):
    key=case['key']
    home=base/key
    home.mkdir()
    src=home/"脚本 源.R"
    doc=home/"base.json"
    edited=home/"edit.json"
    undo=home/"undo.json"
    again=home/"again.json"
    sub=home/"另存 位置" if case['relative'] else home
    sub.mkdir(exist_ok=True)
    copy=sub/"副本 editable.R"
    outputs=list(case["outputs"])+["Rplots.pdf"]
    for out in outputs:
        (home/out).write_bytes(b"ORIGINAL: "+out.encode("utf-8"))
    d=case['script'].replace('@OUT@',str(home/outputs[0]))
    src.write_bytes(d.encode(case['encoding']))
    if case['relative']:
        (home/'表格 输入.csv').write_text('Area,Day,Night\nA,7,9\nB,5,8\nC,3,2\nDiscard,1,1\n',encoding='utf-8')
    old={f: f.read_bytes() for f in home.iterdir() if f.is_file()}
    figure=case['figure']
    try:
        if case['other']:
            choice=chartdoc.open_source(src,doc)
            assert not choice["ok"] and choice.get("code")=="r_figure_choice" and not doc.exists(), choice
            info['choices']=choice['params']['figures']
        opened=selected(src,doc,figure)
        if not opened['ok']:
            info['open']=opened.get('code') or opened.get('reason')
            assert not doc.exists()
            return
        info['open']='ok'
        original=saved(doc)
        facts, marks=raw(src,home/'real-original',figure)
        info['page']=facts['page']
        same(marks,render(doc,home/'opened.svg'))
        answer=check(chartdoc.edit(doc,case['edit'],edited))
        info['check']=wait(answer)
        oldEdit=saved(edited)
        sameData=original['chart']['model']['dataset']==oldEdit['chart']['model']['dataset']
        assert sameData, "model data changed"
        copyFrom=edited
        for e in case['edit']:
            status=wait(check(chartdoc.reset(copyFrom,e['object'],undo)))
            copyFrom=undo
        assert not saved(undo)['overrides']
        same(render(undo,home/'undo.svg'),render(doc,home/'opened.svg'))
        info['undo']='ok'
        written=chartdoc.write_copy(edited,copy)
        if not written['ok']:
            info['write']=written.get('code') or written.get('reason')
            assert not copy.exists()
            return
        info['write']='ok'
        assert info['check']==('ok','')
        blob=copy.read_bytes()
        copied=blob.decode(case['encoding'])
        assert d in copied
        assert blob.endswith(b'\n') == case['nl']
        if case['crlf']:
            assert b'\n' not in blob.replace(b'\r\n',b'')
        preview=render(edited, home/'preview.svg')
        copyFacts,redrawn=raw(copy,home/'real-copy',figure)
        same(redrawn,preview)
        assert facts['page']==copyFacts['page']
        check(selected(copy,again,figure))
        same(redrawn,render(again,home/'again.svg'))
        info['reopen']='ok'
        if case['other']:
            for obj in info['choices']:
                n=obj['index']
                if figure==n: continue
                left, before=raw(src,home/f'other{n}',n)
                right, after=raw(copy,home/f'repeated{n}',n)
                same(after,before)
                assert right['page']==left['page']
            info["others"]="ok"
        command=[rlocate.find_rscript(),'--vanilla']
        if case['encoding']=='gbk': command+=['--encoding=GBK']
        if case['encoding']=='utf-8-sig':
            command += ['-e', 'source(commandArgs(TRUE)[1L], encoding="UTF-8-BOM")']
        command+=[str(copy)]
        standalone=subprocess.run(command, cwd=copy.parent, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,timeout=120)
        info['standalone']=standalone.returncode
        if standalone.returncode!=0:
            raise RuntimeError('Rscript exited '+str(standalone.returncode))
        outfolder = copy.parent / (copy.stem + "_figures")
        assert outfolder.is_dir(), "standalone output folder not created"
        for requested in case["outputs"]:
            files=list(outfolder.rglob(requested))
            assert len(files)==1 and files[0].stat().st_size > 100
            payload=files[0].read_bytes()
            assert (requested.endswith(".svg") and b"<svg" in payload) or (requested.endswith(".png") and payload.startswith(b"\x89PNG")) or (requested.endswith(".pdf") and payload.startswith(b"%PDF")), requested
        svg=[p for p in copy.parent.glob('*/*.svg') if p.parent.name.endswith('_figures')]
        if key in ('reused','table','utf8-bom'):
            for f in sorted(svg):
                if key=='reused' and 'first' not in f.name: continue
                same(chartdoc_r.display(f.read_text(encoding='utf-8')),preview)
                info['standaloneFields']='match'
            assert info.get('standaloneFields')=='match',svg
    finally:
        assert {path:path.read_bytes() for path in old}==old, "original file changed"
        info['protected']=True

app.app.config['TESTING']=True
os.environ['TAVOTTO_WORKER_PYTHON']=pool.find_worker_python()
print("module",chartdoc.__file__,flush=True)
failed=False
for case in CASES:
    if len(sys.argv)>2 and case['key'] not in sys.argv[2:]: continue
    info={'case':case['key']}
    app.reset_projects()
    try:
        run(case,info)
        expected={'missing':'r_missing_values','bad-script':'r_script_failed','other-geometry':'r_not_bar','two-layers':'r_layer_count'}
        if case['key'] in expected:
            assert info['open']==expected[case['key']]
        else:
            assert info.get('open')=='ok' and info.get('write')=='ok' and info.get('reopen')=='ok' and info.get('standalone')==0, info

    except Exception as e:
        traceback.print_exc()
        info["error"]=str(e)[:300]
        failed=True
    print(json.dumps(info,ensure_ascii=False),flush=True)
    (base/f"{case['key']}.json").write_text(json.dumps(info,ensure_ascii=False),encoding='utf-8')
pool.shutdown_all()
raise SystemExit(1 if failed else 0)
