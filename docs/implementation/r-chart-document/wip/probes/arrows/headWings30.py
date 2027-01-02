from pathlib import Path
import os,sys,io,json,re,subprocess
from xml.etree import ElementTree as ET
from unittest.mock import patch
from PIL import Image
import numpy as np
sys.path.insert(0,str(Path.cwd()))
from tests.test_chart_native import setup_chart,native,element
from tavotto.engine import chartlooks,chartpathclip,chartmodel
from tavotto.rchart.lines import stroke
d=Path(os.environ['folder'])
ref=d.parent/'head-real30b'
off=chartpathclip._off_page
def bounds(line):
    if off(line):return True
    if getter:=getattr(line,'_tavotto_segment_heads',None):
        b=line.get_figure().bbox
        return any(np.any((v<b.min)|(v>b.max)) for v,closed in getter()[0])
    return False
def raster(b,s=4):
    data=subprocess.check_output(['rsvg-convert','-w',str(200*s),'-b','white'],input=b)
    return np.array(Image.open(io.BytesIO(data)).convert('RGB'))
def sample(t,k,x,mode):
    key=f'{t}.{k}.{x}'
    z,m,b,frame=setup_chart(size=(200,120),vb=(0,0,200,120))
    a=m['axes'][0]
    a.update(rect=[0,0,200,120],xlim=[0,200],ylim=[0,120],data_on_top=True,clip_data=True)
    m['dataset']['columns'].update(x=[22,x],y1=[60,60],y2=[18,18])
    m['data_digest']=chartmodel.digest_of(m['dataset'])
    sr=m['series'][0]
    heads=dict(type='open' if k=='open' else 'closed',ends='last',head_pt=[52,50])
    if k=='filled':heads['fill']='#9A2139'
    if k=='hollow':heads['fill']='none'
    sr.update(**stroke(t),segment_heads=heads)
    sr.update(style=dict(color='#006699',alpha=.7,linewidth=1.5,linestyle='--' if t=='dashed' else '-'))
    chartmodel.validate_model(m)
    chartmodel.validate_binding(b,m)
    with patch.object(chartpathclip,'_off_page',bounds if mode=='bounds' else off):
        scene=native(m,frame)
    gid='axes_0.lines_0'
    item=element(scene,gid)
    svg=scene['fragment']
    root=ET.fromstring(svg)
    group=root.find(".//*[@id='axes_0.lines_0']")
    assert group is not None
    shaft,wing=group.findall("{*}path")
    reported=item['geometry']['paths'][1]['points']
    dest=d/(key+'.'+mode+'.svg')
    dest.write_bytes(svg if isinstance(svg,bytes) else svg.encode())
    part=ET.Element(root.tag, root.attrib)
    for el in root.iter():
        if el.tag.endswith('}defs'):part.append(el)
    part.append(group)
    paint=raster(ET.tostring(part));target=raster((ref/(key+'.svg')).read_bytes())
    delta=np.abs(paint.astype('i2')-target.astype('i2')).max(axis=2)
    if x==37 and t=='dashed' and k=='open':
        Image.fromarray(np.vstack([target,paint])).save(d/('dash-ref-'+mode+'.png'))
    return dict(key=key,mode=mode,ink=' '.join(wing.get('d').split()),style=wing.get('style'),expected=reported,changed=int((delta>0).sum()),peak=int(delta.max()),n24=int((delta>24).sum()),core=int((delta[:,12:-12]>24).sum()))
rs=[]
for kind in ('open','hollow','filled'):
 for x in (37,155):
    for t in ('dashed','solid'):
        pair=[sample(t,kind,x,mode) for mode in ('current','bounds')]
        rs.extend(pair)
        print(pair[0]['key'],[(r['ink'],r['peak'],r['core']) for r in pair])
        (d/'results.json').write_text(json.dumps(rs,indent=1))
