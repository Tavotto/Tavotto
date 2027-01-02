from pathlib import Path
import xml.etree.ElementTree as ET
import io,subprocess
from PIL import Image, ImageChops
base=Path(__file__).parent/'after-1'
def render(svg):
 raw=subprocess.check_output(['rsvg-convert','-w','1440'],input=svg)
 return Image.open(io.BytesIO(raw)).convert('RGB')
for name in ('two','combo','mixed','guide'):
 folder=base/name
 root=ET.parse(folder/'preview.svg').getroot()
 source=ET.tostring(root)
 changes=[]
 for parent in tuple(root.iter()):
  for n,group in enumerate(parent):
   key=group.get('id','')
   if '.symbols_' not in key: continue
   if len(group)!=1 or len(group[0])!=1 or group[0][0].tag!='{http://www.w3.org/2000/svg}use': continue
   el=group[0][0]
   el.set('id',key)
   for k,v in group[0].attrib.items(): el.set(k,v)
   parent[n]=el
   changes.append((key,el.get('clip-path')))
 out=ET.tostring(root)
 (folder/'raw-use.svg').write_bytes(out)
 a,b=render(source),render(out)
 print(name,changes,ImageChops.difference(a,b).getbbox(),max(v[1] for v in ImageChops.difference(a,b).getextrema()),flush=True)
