"""Use exactly the native public model and draw the same live figure to each backend."""
import os,sys,io,importlib.util,json,subprocess,hashlib
from unittest.mock import patch
from pathlib import Path
from xml.etree import ElementTree as ET
sys.path.insert(0,str(Path.cwd()))
from tests.test_chart_native import setup_chart,native,element
from matplotlib.backends.backend_agg import FigureCanvasAgg,RendererAgg
from matplotlib.figure import Figure
import numpy as np
from PIL import Image
from tavotto.engine import chartlooks,chartpathclip,chartconnections,chartmodel
from tavotto.rchart.lines import stroke
d=Path(os.environ['folder'])
ref=d.parent/'head-real30'
actual=Figure.savefig
def sample(buf,x,s):
    rgb=np.asarray(Image.open(io.BytesIO(buf)).convert('RGB'))
    assert rgb.shape[:2]==(s*120,s*200),rgb.shape
    return rgb[s*51,s*(x-35),:].tolist()
def raster(b,s):
    return subprocess.check_output(['rsvg-convert','-w',str(200*s),'-b','white'],input=b)
def draw(s,style,where,override,mode):
    dash=style=='dashed'
    x0=-40 if where in ('tail','both') else 22
    x1=213 if where in ('head','both') else 155
    source,m,b,frame=setup_chart(size=(200,120),vb=(0,0,200,120))
    a=m['axes'][0]
    a.update(rect=[0,0,200,120],xlim=[0,200],ylim=[0,120],data_on_top=True,clip_data=True)
    m['dataset']['columns'].update(x=[x0,x1],y1=[60,60],y2=[18,18])
    m['data_digest']=chartmodel.digest_of(m['dataset'])
    sr=m['series'][0]
    sr.update(**stroke('solid' if override else style),segment_heads=dict(type='closed',ends='last',head_pt=[52,50],fill='#9A2139'))
    sr.update(style=dict(color='#006699',alpha=.7,linewidth=1.5,linestyle='--' if dash and not override else '-'))
    chartmodel.validate_model(m)
    chartmodel.validate_binding(b,m)
    saved=[]
    def watch(self,*args,**kwargs):
        if kwargs.get('format')=='svg':saved.append(self)
        return actual(self,*args,**kwargs)
    patches=[dict(gid='axes_0.lines_0',prop='linestyle',value='--')] if override else []
    with patch.object(Figure,'savefig',watch):
        result=native(m,frame,patches)
    assert len(saved)==1
    fig=saved[0]
    target=element(result,'axes_0.lines_0')
    assert target['geometry']['fill'] is True
    paths=target['geometry']['paths']
    assert len(paths)==2 and paths[1]['closed']
    expected=sample(raster((ref/(style+'-'+where+'.svg')).read_bytes(),s),x1,s)
    values={}
    for suffix in ('svg','png','pdf'):
      stream=io.BytesIO()
      fig.savefig(stream,format=suffix,dpi=72*s)
      data=stream.getvalue()
      if s==2 and mode=='current' and (where=='tail' or override):
          (d/(style+'-'+where+('-override' if override else '')+'.'+suffix)).write_bytes(data)
      if suffix=='svg': data=raster(data,s)
      if suffix=='pdf':
          data=subprocess.check_output(['pdftoppm','-singlefile','-r',str(72*s),'-png','-'],input=data)
      values[suffix]=sample(data,x1,s)
    fig.clear()
    return dict(s=s,style=style,where=where,override=override,mode=mode,expected=expected,**values,errors=[k for k in values if max(abs(a-b) for a,b in zip(values[k],expected))>2])
orig=chartpathclip._PageRenderer.draw_path
def intact(self,gc,path,transform,rgbFace=None):
    if rgbFace is not None and isinstance(self.renderer,RendererAgg):
        return self.renderer.draw_path(gc,path,transform,rgbFace)
    return orig(self,gc,path,transform,rgbFace)
results=[]
for mode in ('current','intact'):
 with patch.object(chartpathclip._PageRenderer,'draw_path',orig if mode=='current' else intact):
  for s in [1,2,4]:
    for style in ('solid','dashed'):
      for where in ('tail','both','head','inside'):
        for override in ([False] if style=='solid' else [False,True]):
            case=draw(s,style,where,override,mode)
            results.append(case)
            if len(results)<=2 or len(results)==5:print(case)
    (d/'results.json').write_text(json.dumps(results,indent=1))
    data=[r for r in results if s==r['s'] and r['mode']==mode]
    print('done',mode,s,len(data),{k:sum(k in r['errors'] for r in data) for k in ['png','svg','pdf']})
