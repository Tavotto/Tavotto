from pathlib import Path
import io,json,subprocess,sys
from PIL import Image,ImageChops
from tavotto.rchart import axes,layers
base=Path(__file__).parent
v2=base/sys.argv[1]
def image(path):
 raw=subprocess.check_output(['rsvg-convert','--background-color=white','-w','1440',str(path)])
 return Image.open(io.BytesIO(raw)).convert('RGB')
def at(im,points): return [im.getpixel(pos) for pos in points]
def gap(a,b): return max(abs(x-y) for i,j in zip(a,b) for x,y in zip(i,j))
for name in sys.argv[2:]:
 p=v2/name
 if not (p/'preview.svg').is_file():
  print('missing',name,flush=True)
  continue
 facts=json.loads((p/'r.json').read_bytes())
 layer=layers.read(facts)[-1]; panel=facts['cells']['panel']
 ps=[tuple(round(axes.position(layer.axes,panel,d,row[d])*4) for d in ('x','y')) for row in layer.rows]
 points=sorted(set(pos for pos in ps if ps.count(pos)>1)) or sorted(set(ps))
 source=image(p/'source.svg')
 preview=image(p/'preview.svg')
 if name.startswith('clip'):
  print(name,'clip',facts['clip'],'point center',points,flush=True)
  x,y=points[-1]
  sites=[(x-6,y+6),(x-6,y-6),(x+6,y+6),(x+6,y-6),(x-15,y+15),(x+15,y-15)]
  r=at(source,sites); t=at(preview,sites)
  print('  points',sites,'source',r,'preview',t,'delta',gap(r,t),flush=True)
  continue
 old=image(base/'after-1'/name/'preview.svg')
 delta=ImageChops.difference(old,preview)
 print(name,'V1→2 whole image extrema',delta.getextrema(),'bbox',delta.getbbox(),'R→2 center',gap(at(source,points),at(preview,points)),'V0=V2 SVG',(base/name/'preview.svg').read_bytes()==(p/'preview.svg').read_bytes() if (base/name/'preview.svg').is_file() else 'n/a',flush=True)
