"""Independent anchor reconstruction using only grid dimensions, not symbol names."""
from pathlib import Path
from xml.etree import ElementTree as ET
import csv,sys,re,math,statistics,collections
root=Path(sys.argv[1])
def marks(node):
    if node.get("transform"):
        pos=[float(v) for v in re.findall(r"-?\d+(?:\.\d+)?",node.get("transform"))]
        assert len(pos)==3,pos
        x,y,rot=pos
    else:
        x,y,rot=float(node.get("x")),float(node.get("y")),0.
    point=float(re.search(r"font-size:\s*([.\d]+)",node.get("style"))[1])
    return (x,y,rot,point,node.text)
result=[]
for p in sorted(root.glob('anchors-*.csv')):
    rows=list(csv.DictReader(p.open()))
    items=collections.defaultdict(list)
    for n in ET.parse(p.with_suffix('.svg')).getroot().findall(".//{*}text"):
        x,y,rot,pt,c=mark=marks(n)
        i=round(y/160)-1
        items[i].append(mark)
    assert len(items)==len(rows),(p,len(items),len(rows))
    for i,r in enumerate(rows):
        x,y,angle,size,hj,vj,A,D,H,W=map(float,(r[k] for k in ('x','y','rot','size','hj','vj','ascent','descent','height','width')))
        base=[v for v in items[i] if abs(v[3]-size)<.001]
        u,v,theta,_,letter=base[0]
        alpha=math.radians(angle)
        assert abs(math.remainder(theta+angle,360))<.01
        assert all(abs(pt-size)<.001 or abs(pt/size-.7)<.001 for _,_,_,pt,_ in items[i])
        along=math.cos(alpha)*(u-x)-math.sin(alpha)*(v-y)
        across=math.sin(alpha)*(u-x)+math.cos(alpha)*(v-y)
        dx=along+hj*W
        dy=across-vj*(A+D)+D
        result.append(dict(**r,lead=letter,dx=dx,dy=dy,dh=H-A-D,across=across,along=along))
with (root/'deviations.csv').open("w") as out:
    w=csv.DictWriter(out,fieldnames=list(result[0]));w.writeheader();w.writerows(result)
print('total',len(result))
for key in ['family','rot','j','word']:
    for value in sorted({r[key] for r in result}):
        rows=[r for r in result if r[key]==value]
        print(key,value,*(f'{axis}={max(abs(r[axis]) for r in rows):.5f}' for axis in ['dx','dy','dh']))
for axis in ['dx','dy']:
    r=max(result,key=lambda t:abs(t[axis]))
    print('largest',axis,r)
