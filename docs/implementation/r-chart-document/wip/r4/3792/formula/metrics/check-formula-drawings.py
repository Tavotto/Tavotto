from pathlib import Path
from xml.etree import ElementTree as ET
import re,sys,math,json
root=Path(sys.argv[1])
assert len(list(root.glob("*/*.svg")))==16
def extract(node):
    row={}
    raw=dict((k.strip(),v.strip()) for k,_,v in (p.partition(':') for p in node.get('style').split(';') if p.strip()))
    row["s"]=''.join(node.itertext())
    row["pt"]=float(raw["font-size"][:-2])
    row["font"]=raw["font-family"].strip('"')
    row["style"]=raw.get("font-style","normal")
    row["advance"]=float(node.get('textLength')[:-2])
    if node.get("transform"):
        row["pos"]=[float(v) for v in re.findall(r"-?\d+(?:\.\d+)?",node.get('transform'))]
    else:
        row["pos"]=[float(node.get('x')),float(node.get('y')),0.]
    return row

observations={}
def sample(path):
    tree=ET.parse(path).getroot()
    data=[extract(node) for node in tree.findall('.//{*}text')]
    name=path.parent.name
    mult=2 if path.stem=='double' else 1
    normal={'axis':11.,'fraction':13.2,'superscript':13.2}.get(name,8.8)*mult
    if name in {'superscript','fraction'}:
        # The title is painted last. Match the two title glyphs by order to avoid
        # the ordinary 2 tick and include a doubled fraction's lower row.
        relevant=data[-2:]
        assert [x['s'] for x in relevant]==['α','2' if name=='superscript' else 'β']
    elif name=='axis':
        relevant=[x for x in data if x['pos'][2] and x['s'] in {'C','O','2','CO'}]
    elif name in {'greek','radical','fraction-ticks'}:
        relevant=[x for x in data if x['s'] in {'α','β','δ','a','b'}]
    else:
        relevant=[x for x in data if x['s'] in {'x','y','z','g','−','1','n','+','β'} and x['pos'][1]>210]
    assert relevant,(name,path.stem)
    observations[name,path.stem]=relevant
    return normal,relevant

for test in sorted(root.iterdir()):
    if not test.is_dir():continue
    name=test.name
    normal,base=sample(test/'base.svg')
    large,doubled=sample(test/'double.svg')
    print(name,'regular',normal,'elements',[(x['s'],x['pt']) for x in base],flush=True)
    assert normal*2==large
    assert [(x['s'],x['font'],x['style']) for x in base]==[(x['s'],x['font'],x['style']) for x in doubled],name
    assert all(abs(a['pt']*2-b['pt'])<=.011 for a,b in zip(base,doubled,strict=True)),name
    if name in {'ticks','descenders','superscript','axis'}:
        pts=sorted(set(x['pt'] for x in base))
        assert len(pts)==2 and abs(pts[0]/pts[1]-.7)<.001,(name,pts)
(root/'rows.json').write_text(json.dumps({"/".join(k):v for k,v in observations.items()},ensure_ascii=False,indent=2))
print('all',len(observations),'checked')
