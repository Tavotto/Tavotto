from pathlib import Path
import io,json,subprocess,sys
from PIL import Image
from tavotto.rchart import axes,layers
base=Path(__file__).parent
target=base/sys.argv[1]
for name in sys.argv[2:]:
 loc=base/name
 facts=json.loads((loc/'r.json').read_bytes())
 layer=layers.read(facts)[-1]
 panel=facts['cells']['panel']
 positions=[tuple(round(axes.position(layer.axes,panel,d,row[d])*4) for d in ('x','y')) for row in layer.rows]
 sites=sorted(set(p for p in positions if positions.count(p)>1))
 if not sites: sites=sorted(set(positions))
 print(name,'centres',sites)
 photos=[]
 for which,path in [('R',loc/'source.svg'),('before',loc/'preview.svg'),('after',target/name/'preview.svg')]:
  png=subprocess.check_output(['rsvg-convert','-w','1440',str(path)])
  image=Image.open(io.BytesIO(png)).convert('RGB')
  values=[image.getpixel(p) for p in sites]
  photos.append(values)
  print(' ',which,values,flush=True)
 print(' channel difference',*[max(abs(a-b) for x,y in zip(photos[0],vals) for a,b in zip(x,y)) for vals in photos[1:]])
 print(' bytes_equal', (loc/'preview.svg').read_bytes()==(target/name/'preview.svg').read_bytes())
