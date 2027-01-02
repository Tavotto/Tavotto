"""Carry forward edits to three distinct ggplot2 layers through successive independent copies."""
from legendTools31 import *
def selected(path):
    arr=read(path)['chart']['binding']['legend'][0]['entries']
    rootnode=ET.fromstring(path.with_suffix('.svg').read_bytes())
    marks={row['series_id']:set(row['legend_svg_ids']) for row in doc.objects(path) if row.get('series_id') and 'legend_svg_ids' in row}
    byid={}
    for entry in arr:
        idx=entry['index']
        item=entry['series']
        assert marks[item],(item,'empty selection')
        assert all(marks[item]==marks[k] for k in entry.get('members',[]))
        assert all(marks[k].isdisjoint(marks[item]) for k in byid)
        def sample(suffix):
            el=rootnode.find(f".//*[@id='grid_legend_0.sample_{idx}{suffix}']")
            assert el is not None
            paths=el.iter(svg._SVG+'path')
            path,=[p for p in paths if svg._box(p)]
            return (svg._fill(path,'NONE'),float(svg._style(path,'stroke-width') or 1.))
        byid[item]=[sample('')]
        if entry.get('sample')=='series_style' and len(entry.get('overlay',[]))==2:
            byid[item].append(sample('_1'))
    return byid
def one_pass(path,n,idx,kind,hue,previous):
    key='run'+str(n);folder=root/key;folder.mkdir()
    opened=folder/'original.json'
    state=doc.open_source(path,opened,figure=idx);save(folder/'state.json',state)
    check('open',state)
    assert read(opened)['source']['figure']==idx
    check('render',doc.render(opened,folder/'original.svg'))
    eq(plot(previous,idx),folder/'original.svg')
    before=selected(opened)
    print('before',n,idx,before,flush=True)
    q=read(opened)['chart'];sr=q['model']['series']
    assert sr[0]['id']=='g1'
    if kind in ['group','single']:
        group=next(v["members"] for v in q['binding']['legend'][0]['entries'] if v['series']=='g1')
        assert len(group)==2
        target=group[0] if kind=='single' else group[1]
        item='fill_'+str([s["id"] for s in sr].index(target))
    else:
        item={'bar':'barseries_0','band':'fill_0','pen':'lines_0'}[kind]
    k='axes_0.'+item
    edited=folder/'preview.json'
    response=doc.edit(opened,[dict(object=k,prop='linewidth' if kind=='pen' else 'facecolor',value=hue)],edited)
    save(folder/'edit.json',response);check('edit',response)
    check('render preview',doc.render(edited,folder/'preview.svg'))
    status=settled(response);save(folder/'status.json',status)
    assert status['state']=='ok',status.get('code')
    after=selected(edited)
    print('after',n,idx,kind,after,flush=True)
    assert all(before[s]==after[s] for s in before if s!='g1')
    if kind=='bar':
        assert after['g1'][0][0]==hue and after['g1'][1]==before['g1'][1]
    if kind=='band':
        assert after['g1'][1][0]==hue and after['g1'][0]==before['g1'][0]
    if kind=='pen':
        assert before['g1'][0]==after['g1'][0] and before['g1'][1][0]==after['g1'][1][0]
        assert before['g1'][1][1]!=after['g1'][1][1]
    if kind=='single':assert before==after
    if kind=='group':assert after['g1'][0][0]==hue and before['g1'][0][0]!=hue
    reverse=folder/'undo.json'
    undo=check('undo',doc.reset(edited,k,reverse))
    assert settled(undo)['state']=='ok'
    check('undo render',doc.render(reverse,folder/'undo.svg'))
    assert digest(folder/'original.svg')==digest(folder/'undo.svg')
    cp=work/('test '+str(n)+'.R')
    write=doc.write_copy(edited,cp);save(folder/'write.json',write)
    check('save',write)
    assert path.read_bytes() in cp.read_bytes()
    now=observe(cp,'result'+str(n),n%2==0)
    if kind!='pen':assert hue.lower() in plot(now,idx).read_text().lower()
    same_pixels(folder,previous,now,idx)
    again=folder/'reopen.json'
    check('reopen',doc.open_source(cp,again,figure=idx))
    check('redraw',doc.render(again,folder/'reopen.svg'))
    eq(plot(now,idx),folder/'reopen.svg')
    assert selected(again)==after
    assert offsets(opened)==offsets(again)
    if idx==2:assert sum(map(len,offsets(opened)))>=35
    exact=inspect_pair(folder/'preview.svg',folder/'reopen.svg');save(folder/'pixels.json',exact)
    assert exact['changed']==0 and exact['labels_match']
    return cp,now
plan=[(1,'bar','#247581'),(2,'single','#924574'),(3,'single','#326A92'),(1,'pen',2.3),
      (2,'group','#924574'),(3,'group','#326A92'),(1,'band','#B45135')]
def main():
    start=time.monotonic()
    reference=observe(source,'reference')
    options=choices(source,'first')
    current=source
    inputs={source:digest(source)}
    with chartjob.reusing():
        for i,(idx,kind,hue) in enumerate(plan,1):
            current,reference=one_pass(current,i,idx,kind,hue,reference)
            assert all(digest(p)==h for p,h in inputs.items())
            inputs[current]=digest(current)
            verify_source();print('pass',i,'figure',idx,round(time.monotonic()-start,1),flush=True)
    assert choices(current,'last')==options
    verify_source()
    print('completed',round(time.monotonic()-start,2))
if __name__=='__main__':
    try:main()
    finally:
        verify_source();pool.shutdown_all(wait=True)
