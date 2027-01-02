import csv,math,sys,statistics,collections
from pathlib import Path
from xml.etree import ElementTree as ET
folder=Path(sys.argv[1])
rows=list(csv.DictReader((folder/'rows.csv').open()))
cells=[]
summary=collections.defaultdict(list)
files=sorted(folder.glob('*-*.svg'))
assert len(files)==18
for path in files:
    family,size=path.stem.rsplit('-',1)
    size=float(size)
    metrics={(v['word'],float(v['scale'])):v for v in csv.DictReader(path.with_suffix('.csv').open())}
    def rise(t):return float(metrics[t,1.]['ascent'])
    x=rise('x')
    cap=rise('H')
    groups=collections.defaultdict(list)
    for word in ET.parse(path).getroot().findall('.//{*}text'):
        style=dict((pair.partition(':')[0].strip(),pair.partition(':')[-1].strip()) for pair in word.get('style').split(';') if pair.strip())
        left,y=float(word.get('x')),float(word.get('y'))
        groups[round(y/64.)-1].append(dict(x=left,y=y,w=float(word.get('textLength')[:-2]),
                  pt=float(style['font-size'][:-2]),font=style['font-family'].strip('"'),s=word.text,
                  italic=style.get('font-style')=='italic'))
    assert len(rows)==len(groups)
    for i,info in enumerate(rows):
        words=groups[i]
        base=[w for w in words if w['pt']==size]
        top=[w for w in words if w['pt']!=size and w['y']<base[-1]['y']]
        lower=[w for w in words if w['pt']!=size and w['y']>=base[-1]['y']]
        expression=info['expr']
        assert top and bool(lower)==bool(info['sub']), (family,size,expression,words)
        assert all(abs(w['pt']-.7*size)<1e-7 for w in top+lower)
        text=''.join(w['s'] for w in top)
        expected={'2':'2','-1':'−1','n':'n','"+"':'+','g':'g','italic(y)':'y','beta':'β','"−1"':'−1'}[info['script']]
        supers=base[-1]['y']-top[0]['y']
        assert len({w['y'] for w in top})==1
        subs=0 if not lower else lower[0]['y']-base[-1]['y']
        gap=top[0]['x']-(base[-1]['x']+base[-1]['w'])
        lower_gap=0 if not lower else lower[0]['x']-(base[-1]['x']+base[-1]['w'])
        ital=.15*rise(info['base']) if base[-1]['italic'] else 0.
        gaps=[round(s['x']-t['x']-t['w'],3) for t,s in zip(top,top[1:])]
        run_fonts=' / '.join(dict.fromkeys(w['font'] for w in top))
        counts=(len(top),text,expected)
        row=dict(font=family,points=size,expr=expression,script=info['script'],sub=info['sub'],glyphs=text,
                 expected=expected,runs=len(top),faces=run_fonts,super_rise=supers,super_err=supers-.95*x,
                 sub_drop=subs,sub_err=subs-.45*cap if lower else 0.,
                 super_kern=gap,super_kern_error=gap-2*ital,sub_kern_error=lower_gap-ital if lower else 0.,
                 internal_gaps=str(gaps))
        cells.append(row)
        summary[info['script']].append(row)
with (folder/'measured.csv').open('w') as fp:
    writer=csv.DictWriter(fp,fieldnames=list(cells[0].keys()))
    writer.writeheader();writer.writerows(cells)
for key,entries in summary.items():
    positions=['super_err','sub_err','super_kern_error','sub_kern_error']
    worst=[max(entries,key=lambda r:abs(r[name])) for name in positions]
    print(key,len(entries),'runs',set(r['runs'] for r in entries),'raw',set(r['glyphs'] for r in entries),
          'max',*[round(abs(v[p]),4) for v,p in zip(worst,positions)],'example',worst[0]['expr'])
print('total',len(cells),'lower',sum(bool(r['sub']) for r in cells),
      'unexpected glyphs',sum(r['glyphs']!=r['expected'] for r in cells))
