"""Measure ordinary native Python plot hit changes when distant points are added.
No alternate picking routine. Every probe goes through the unmodified repository."""
from pathlib import Path
import sys, os, itertools, json
out=Path(os.environ['folder'])
sys.path.insert(0,str(Path.cwd()/'src/tavotto/engine'))
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import manifest as M,overrides as O
families=['scatter','line']
items=[]
for typ,paint,counts,sz,alpha in itertools.product(families,['filled','edged','outline','plus','through'],[(1,1),(1,5),(5,1),(4,4)],[(8,8),(6,12),(12,6)],[0.4,0.5,1.0]):
    # Every case starts with a shared, exactly centred point in each of two groups.
    # Only the number of *distant* points changes within a block.
    fig,ax=plt.subplots(figsize=(4.5,3.3))
    ax.set(xlim=(-1,1),ylim=(-1,1),xticks=[],yticks=[])
    for j,(n,c,r) in enumerate(zip(counts,('#05598a','#cd5427'),sz)):
        xy=[(0,0)]+[(v,0.65*(-1 if not j else 1)) for v in [-.7,-.3,.3,.7][:n-1]]
        x,y=map(list,zip(*xy))
        fill=c if paint!='outline' else 'none'
        edge='none' if paint in ['filled','through'] else c
        marker='+' if paint=='plus' else 'o'
        if typ=='scatter':
            kw={'c':c} if paint=='plus' else {'facecolors':fill,'edgecolors':edge}
            ax.scatter(x,y,s=r*r,marker=marker,alpha=alpha,linewidths=0.9,zorder=2+j,**kw)
        else:
            ax.plot(x,y,ls='none',ms=r,mfc=fill,mec=edge,mew=.9,marker=marker,color=c,alpha=alpha,zorder=2+j)
    if paint=='through':ax.plot([-.9,.9],[0,0],lw=1,c='#476659',zorder=1)
    fig.canvas.draw()
    state=O.FigState(fig)
    M.instrument(state)
    m=M.build_manifest(state,'Native')
    pt=ax.transData.transform((0.,0.))/np.array([fig.bbox.width,fig.bbox.height])
    ids=[f'axes_0.{"scatter" if typ=="scatter" else "lines"}_{i}' for i in range(2)]
    elements=[next(e for e in m['elements'] if e['gid']==g) for g in ids]
    geometry=[e['geometry'] for e in elements]
    if not items or (typ,paint)!=(items[-1]['typ'],items[-1]['paint']):
        print(typ,paint,[(e['role'],e['geometry']['kind'],e['geometry']['fill'],e['geometry']['stroke'],len(e['geometry']['paths']),e['geometry'].get('paint_order'),e['geometry'].get('fill_alpha')) for e in elements],flush=True)
    assert geometry[0]['paint_order']<geometry[1]['paint_order']
    items.append(dict(typ=typ,paint=paint,counts=counts,sz=sz,alpha=alpha,pt=[pt[0],1-pt[1]],ids=ids,m=m))
    plt.close(fig)
print('manifests',len(items),matplotlib.__version__,flush=True)
(out/'native.json').write_text(json.dumps(items))
