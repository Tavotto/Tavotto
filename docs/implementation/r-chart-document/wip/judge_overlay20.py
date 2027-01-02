"""Independent probes against release builds. All inputs synthesized by probes16.py."""
import argparse, collections, json, re, os, time, traceback, subprocess
from pathlib import Path
from xml.etree import ElementTree as ET
import io
import numpy as np
from PIL import Image
from audit19 import (ROOT, ENGINE, save, digest, tree, run, check, settled, doc, adapter, chartjob,
                   redraw, compare, pool, R_ENV, RUNNER)
from clip_read15 import read, same_clip

def load(p):
    return json.loads(p.read_bytes())
def raster(path):
    pic=subprocess.run(["rsvg-convert","-w","1080","-b","white",str(path)],capture_output=True,check=True,timeout=180)
    return np.asarray(Image.open(io.BytesIO(pic.stdout)).convert("RGB"))
def labels(path):
    e=ET.fromstring(path.read_bytes())
    return [''.join(t.itertext()).strip() for t in e.iter('{http://www.w3.org/2000/svg}text') if ''.join(t.itertext()).strip()]
def inspect_pair(a,b):
    compare(a,b)
    aa=raster(a)
    bb=raster(b)
    assert aa.shape==bb.shape
    delta=np.abs(aa.astype('i2')-bb.astype('i2')).max(axis=2)
    return dict(sum_abs=int(delta.sum()),changed=int(np.sum(delta>0)),
                above24=int(np.sum(delta>24)),above128=int(np.sum(delta>128)),
                labels_match=collections.Counter(labels(a))==collections.Counter(labels(b)))
def serial(d):
    data=load(d)
    model=data["chart"]["model"]
    vals=doc.values(data)
    return dict(series=[dict(id=v['id'],kind=v['kind'],order=v.get('row_order'),rule=v.get('reference_line')) for v in model["series"]],
                legends=model.get("legends"),values=vals)
def clips(folder,spec):
    views={}
    for key in ('original','opened','undo','preview','redrawn','reopened'):
        if not (folder/(key+'.svg')).is_file():continue
        views[key]=read((folder/(key+'.svg')).read_bytes(),spec['name'],key in ('original','redrawn'))
    comparisons={}
    for pair in [('original','opened'),('original','undo'),('redrawn','preview'),('redrawn','reopened')]:
        if all(k in views for k in pair):
            comparisons['-'.join(pair)]=same_clip(*(views[k] for k in pair))
    save(folder/'clips.json',dict(views=views,max_errors=comparisons))
    return comparisons
def review(out,spec):
    checks={}
    if (out/'opened.json').is_file():save(out/'native.json',serial(out/'opened.json'))
    for a,b in [('original','opened'),('redrawn','preview'),('redrawn','reopened'),('preview','reopened')]:
        pair=[out/(f+'.svg') for f in (a,b)]
        if all(p.is_file() for p in pair) and not (spec['name'] in ('random','random-twice') and a=='original'):
            checks[f'{a}-{b}']=inspect_pair(*pair)
    if spec['task']=='r3extra':checks['bounds']=clips(out,spec)
    if (out/'reopened.json').is_file():
        rest=serial(out/'reopened.json')
        save(out/'copy-native.json',rest)
        if spec['task'].startswith('r6') and 'jitter' in spec['descr'].lower() or spec['name'] in ('dist-jitter','dist-jitter-point','dist-box-dots','random','multi-mixed'):
            for i in range(2):
                redraw(out/'copy.R',out/f'fresh-{i}.svg')
                checks[f'fresh-{i}']=inspect_pair(out/'redrawn.svg',out/f'fresh-{i}.svg')
                assert not checks[f'fresh-{i}']['changed']
    save(out/'review.json',checks)
def stochastic(inp,out,spec):
    # With no seed, opening is a distinct realization. Verify every replay from that one onward.
    opened=out/'opened.json'
    src=inp/'figure.R'
    got=doc.open_source(src,opened)
    if not got.get('ok'):
        assert not any(out.iterdir())
        return got['code']
    check('render',doc.render(opened,out/'opened.svg'))
    first=load(opened)['chart']['model']['dataset']['columns']
    assert first
    for j in range(2):
        check('redraw',doc.render(opened,out/f'open-again-{j}.svg'))
        assert (out/'opened.svg').read_bytes()==(out/f'open-again-{j}.svg').read_bytes()
    changed=out/'edited.json'
    response=check('edits',doc.edit(opened,spec['edits'],changed))
    status=settled(response)
    assert status['state']=='ok',status.get('code')
    assert load(changed)['chart']['model']['dataset']['columns']==first
    check('edited',doc.render(changed,out/'preview.svg'))
    assert (out/'opened.svg').read_bytes()!=(out/'preview.svg').read_bytes()
    latest=changed
    for idx,k in enumerate(dict.fromkeys(e['object'] for e in spec['edits'])):
        next_path=out/f'undo-{idx}.json'
        undo=check('undo',doc.reset(latest,k,next_path))
        latest=next_path
    assert settled(undo)['state']=='ok'
    check('undo preview',doc.render(latest,out/'undo.svg'))
    assert (out/'opened.svg').read_bytes()==(out/'undo.svg').read_bytes()
    copy=out/'copy.R'
    save(out/'copy-result.json',check('write',doc.write_copy(changed,copy)))
    was=digest(copy)
    redraw(copy,out/'redrawn.svg')
    check('reopen',doc.open_source(copy,out/'reopened.json'))
    check('reopen preview',doc.render(out/'reopened.json',out/'reopened.svg'))
    assert was==digest(copy)
    assert load(out/'reopened.json')['chart']['model']['dataset']['columns']==first
    return 'ok'
def single(inp,out,spec,fast):
    if spec['name'] in ('random','random-twice'):
        assert not fast
        result=stochastic(inp,out,spec)
    else:
        result=run(inp,out,spec,fast=fast)
    if result=='ok':review(out,spec)
    elif (out/'opened.json').is_file():save(out/'native.json',serial(out/'opened.json'))
    return result

def main():
    p=argparse.ArgumentParser()
    p.add_argument('task',choices=['combined','distkey','r4edge','keysna','r4sides','r4special','r4axes','r6special','clip','s4more','s6more','r3extra','r4a','r4b','r6a','r6b','r6c'])
    p.add_argument('tag')
    p.add_argument('cases',nargs='*')
    p.add_argument('--fast',action='store_true')
    p.add_argument('--edits',type=Path)
    args=p.parse_args()
    assert re.fullmatch(r'[a-z0-9-]+',args.tag)
    assert (ROOT/'studies'/args.task).is_dir()
    src=ROOT/'studies'/args.task
    fixes=load(args.edits) if args.edits else {}
    results=ROOT/'matrix-16'/args.tag
    results.mkdir()
    todo=args.cases or sorted(d.name for d in src.iterdir() if d.is_dir())
    revision=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
    identity=load(ROOT/'matrix-16'/(Path.cwd().name+'-identity.json'))
    assert revision==identity['commits'][0]
    treeid=subprocess.check_output(['git','write-tree'],text=True).strip()
    assert treeid==identity['staged'] and not subprocess.check_output(['git','diff','--name-only'])
    for fn,d in identity['files'].items():assert digest(Path(fn))==d
    assert len(todo)==len(set(todo)) and set(todo)<={d.name for d in src.iterdir()}
    save(results/'identity.json',dict(version=revision,src=treeid,engine=ENGINE,task=args.task,fast=args.fast,todo=todo,edits=fixes))
    summary={}
    try:
        for key in todo:
            inp=src/key
            spec=load(inp/'spec.json')
            if key in fixes:spec['edits']=fixes[key]
            start=time.monotonic()
            out=results/key
            out.mkdir()
            initial=tree(inp)
            try:
                state=single(inp,out,spec,args.fast)
            except Exception as exc:
                state='exception:'+type(exc).__name__+':'+str(exc)[:240]
                (out/'traceback').write_text(traceback.format_exc())
                if (out/'opened.json').is_file():save(out/'native.json',serial(out/'opened.json'))
            assert initial==tree(inp)
            assert subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()==revision
            data=dict(seconds=round(time.monotonic()-start,2),state=state,expected=spec['expected'],sha=spec['sha'],unchanged=True)
            summary[key]=data
            save(results/'results.json',summary)
            print(args.tag,key,state,data['seconds'],flush=True)
    finally:pool.shutdown_all(wait=True)
    rejected={k:v['state'] for k,v in summary.items() if v['state']!=v['expected']}
    print('complete',len(summary),'unexpected',len(rejected),flush=True)
    return int(bool(rejected))
if __name__=='__main__':raise SystemExit(main())
