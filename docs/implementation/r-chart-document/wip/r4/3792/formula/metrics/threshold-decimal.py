from pathlib import Path
import os,sys,csv,collections,statistics
from decimal import Decimal
from xml.etree import ElementTree as ET
D=Path(sys.argv[1])
rows=list(csv.DictReader((D/'rows.csv').open()))
byrow=collections.defaultdict(list)
for text in ET.parse(D/'rows.svg').getroot().findall('.//{*}text'):
    y=float(text.get('y'))
    byrow[round(y/95)-1].append((y,text.text))
assert len(byrow)==len(rows)
measurements=[]
for i,r in enumerate(rows):
    upper,main,bottom=sorted(byrow[i])
    assert main[1]=='x'
    X,H,A,Dp=[float(r[k]) for k in ('x','H','A','D')]
    u=.95*X
    v=.45*H
    g=Decimal(".95")*Decimal(r["x"])+Decimal(".45")*Decimal(r["H"])-Decimal(r["A"])-Decimal(r["D"])
    delta=main[0]-upper[0]-u
    shift=max(0.,Dp-.15*X)
    expected=shift if g<Decimal('4.32') else 0.
    measurements.append(dict(**r,gap=g,move=delta,shift=shift,err=delta-expected,errlower=bottom[0]-main[0]-v+expected))
valid=[r for r in measurements if r['shift']>.02]
low=[r for r in valid if r['move']>.02]
high=[r for r in valid if r['move']<=.02]
print('samples',len(measurements),'moves',len(low),'same',len(high),'boundary',max(r['gap'] for r in low),min(r['gap'] for r in high))
for k in ('err','errlower'):
    worst=max(measurements,key=lambda r:abs(r[k]))
    out=[r for r in measurements if abs(r[k])>.02]
    print(k,'worst',worst,'bad',len(out))
    if out:print('examples',[(r['family'],r['size'],r['upper'],r['tail'],round(r['gap'],4),round(r[k],4)) for r in out[:6]])
with (D/'residuals.csv').open('w') as f:
    writer=csv.DictWriter(f,fieldnames=list(measurements[0]))
    writer.writeheader()
    writer.writerows(measurements)
