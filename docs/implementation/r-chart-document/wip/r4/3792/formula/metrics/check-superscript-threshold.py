from pathlib import Path
import os,csv,collections,statistics,sys
root=Path(sys.argv[1])
metrics={}
for p in sorted(root.glob('*-*.csv')):
    for m in csv.DictReader(p.open()):
        metrics[m['family'],float(m['size']),m['word'],float(m['scale'])]=m
raw=list(csv.DictReader((root/'measured.csv').open()))
results=[]
for row in raw:
    family=row['font']
    size=float(row['points'])
    def read(word,key,scale):
        return float(metrics[family,size,word,scale][key])
    x=read('x','ascent',1.)
    cap=read('H','ascent',1.)
    depth=read(row['script'],'descent',.7)
    paired=bool(row['sub'])
    gap=.95*x+.45*cap-depth-read(row['sub'][1],'ascent',.7) if paired else 0.
    delta=max(0.,depth-.15*x) if paired and gap<4.32 else 0.
    base=row['expr'].split('^')[0].split('[')[0]
    kern=.15*read(base,'ascent',1.) if base.startswith('italic') else 0.
    offsets=dict(
        sup=float(row['super_rise'])-(.95*x+delta),
        lowererr=float(row['sub_drop'])-(.45*cap-delta) if paired else 0.,
        supgap=float(row['super_kern'])-kern*(1+int(paired)),
        subgap=float(row['sub_kern_error']),
        shift=delta)
    results.append(dict(**row,**offsets))
for script in sorted(set(r['script'] for r in results)):
    chosen=[r for r in results if r['script']==script]
    print(script,len(chosen),*[round(max(abs(r[k]) for r in chosen),4) for k in ('sup','lowererr','supgap','subgap','shift')])
for k in ('sup','lowererr','supgap','subgap'):
    row=max(results,key=lambda r:abs(r[k]))
    print('worst',k,round(row[k],5),row['font'],row['expr'],row['points'])
print('-minus-',set((r['faces'],r['internal_gaps']) for r in results if r['script']=='-1'))
with (root/'threshold.csv').open('w') as out:
    writer=csv.DictWriter(out,fieldnames=list(results[0].keys()))
    writer.writeheader();writer.writerows(results)
