"""Compare Agg crop vs a page with surrounding margins. All ends, including arrow vertices, are within the wide control page."""
import os,sys,json
from unittest.mock import patch
from pathlib import Path
from matplotlib.backends.backend_agg import FigureCanvasAgg,RendererAgg
from matplotlib.figure import Figure
import numpy as np
from PIL import Image
from tavotto.engine import chartlooks,chartpathclip,chartconnections,chartarrows
from tavotto.rchart.lines import stroke
d=Path(os.environ['folder'])
orig=chartpathclip._PageRenderer.draw_path
def intact(self,gc,path,transform,rgbFace=None):
    if rgbFace is not None and isinstance(self.renderer,RendererAgg):
        return self.renderer.draw_path(gc,path,transform,rgbFace)
    return orig(self,gc,path,transform,rgbFace)
off=chartpathclip._off_page
def bounds(line):
    if off(line):return True
    if getter:=getattr(line,'_tavotto_segment_heads',None):
        b=line.get_figure().bbox
        return any(np.any((v<b.min)|(v>b.max)) for v,closed in getter()[0])
    return False
def draw(s,where,kind,extra,mode):
    p=extra
    width,height=200+2*p,120+2*p
    fig=Figure(figsize=(width/72,height/72),dpi=72*s)
    canvas=FigureCanvasAgg(fig)
    ax=fig.add_axes((0,0,1,1))
    ax.set(xlim=(-p,200+p),ylim=(-p,120+p))
    ax.set_axis_off()
    x,y=where
    line,=ax.plot(x,y,color='#006699',alpha=.7,linewidth=1.5,linestyle='--',gid='test')
    chartpathclip.preserve_rows(line)
    pen=stroke('dashed')
    line.set_solid_capstyle(pen["line_cap"])
    line.set_solid_joinstyle(pen["line_join"])
    line.set_dash_joinstyle(pen["line_join"])
    chartconnections.apply_dash_stroke(line,pen["dash_stroke"],curve=True)
    if kind!='plain':
        hp=dict(type='closed' if kind!='open' else 'open',ends='last',head_pt=[52,50])
        if kind=='hollow':hp['fill']='none'
        if kind=='filled':hp['fill']='#9A2139'
        chartarrows.attach(line,hp,1)
    with patch.object(chartpathclip._PageRenderer,'draw_path',orig if mode=='current' else intact),patch.object(chartpathclip,'_off_page',bounds if mode=='bounds' else off),chartlooks.without() as applied:
      canvas.draw()
      data=np.array(canvas.buffer_rgba())[s*p:s*(120+p),s*p:s*(200+p),:3]
      if extra:assert not applied
    fig.clear()
    return data
rows=[]
points={'inside':([21,155],[60,60]),'tail':([-40,155],[60,60]),'head':([22,213],[60,60]),'both':([-40,213],[60,60]),'wingonly':([22,37],[60,60]),'lower':([22,155],[14,14]),'higher':([22,155],[106,106]),'angled':([12,176],[32,119]),'backward':([222,-7],[80,22])}
for s in [2,1,4]:
 for label,where in points.items():
    for kind in ['plain','open','hollow','filled']:
        ref=draw(s,where,kind,128,'current')
        for mode in ['current','intact','bounds']:
            got=draw(s,where,kind,0,mode)
            di=np.abs(ref.astype('i2')-got.astype('i2')).max(axis=2)
            inside=di[s*3:-s*3,s*3:-s*3]
            row=dict(s=s,where=label,kind=kind,mode=mode,changed=int((di>0).sum()),maxd=int(di.max()),n24=int((di>24).sum()),core=int((inside>24).sum()),peak=int(inside.max()))
            rows.append(row)
            if s==2 and label in ('wingonly','head','tail') and kind in ('open','filled','hollow'):
                path=d/(label+'-'+kind+'-'+mode+'.png')
                Image.fromarray(np.vstack([ref,got, np.broadcast_to(di.astype('u1')[:,:,None],got.shape)])).save(path)
    (d/'raster.json').write_text(json.dumps(rows,indent=1))
    print(s,label,[(r['kind'],r['mode'],r['n24'],r['core']) for r in rows[-12:] if r['n24'] or r['core']])
