from pathlib import Path
import subprocess, io, sys,json
from xml.etree import ElementTree as ET
from PIL import Image
from tavotto.rchart import layers
for name in sys.argv[1:]:
 wd=Path(__file__).resolve().parent/name
 print('CASE',name,flush=True)
 source=ET.parse(wd/'source.svg')
 samples=sorted({(round(float(c.get('cx'))*4),round(float(c.get('cy'))*4)) for c in source.iter('{http://www.w3.org/2000/svg}circle') if float(c.get('cx')) < 310})
 for k in ('source','preview'):
  raw=subprocess.check_output(['rsvg-convert','-w','1440',str(wd/(k+'.svg'))])
  (wd/(k+'.png')).write_bytes(raw)
  pic=Image.open(io.BytesIO(raw)).convert('RGB')
  print(k,pic.size,[(p,pic.getpixel(p)) for p in samples],flush=True)
 facts=json.loads((wd/'r.json').read_text())
 entries=layers.read(facts)
 for lyr in entries:
  print('layer key',lyr.kind,list(lyr.geometry.keys(lyr)))
  for item in lyr.series:
   for prop,value in [('linestyle','--'),('marker','D'),('color','#3567B2'),('markersize',8.5),('visible',False)]:
    rec={'object':item.gid,'prop':prop,'after':value,'writable':False,'reason':''}
    layers.plan(entries,rec,{(item.gid,prop)})
    print(item.gid,lyr.kind,prop,rec.get('locators',rec.get('reason')))
