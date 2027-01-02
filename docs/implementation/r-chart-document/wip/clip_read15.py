"""Read text clip rectangles independently. All scripts and controls are local synthetic data."""
from pathlib import Path
import copy, io, json, os, re, subprocess, sys
import xml.etree.ElementTree as ET
from PIL import Image
from clip_cases15 import ROOT,HOME,digest
S='{http://www.w3.org/2000/svg}'
ET.register_namespace('',S[1:-1])
ET.register_namespace('xlink','http://www.w3.org/1999/xlink')
num=r'[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][+-]?\d+)?'
words={'upper':['3','12','4','-2'],'lower':['pgy','two','eight'],'subtitle':['January','June','October'],
       'flip-move':['one','two','three','four'],'tilted':['flat','upturn','end'],
       'cut-1':['4','7','8','10'],'cut-2':['4','7','8','10']}
words['lower-edge']=words['lower']
words['neg-edge']=words['vert-edge']=words['tilted']
def corners(x,y,w,h):
    return (x,y,x+w,y+h)
def rectangle(node):
    assert not node.get('transform')
    if node.tag==S+'rect':
        return corners(*[float(node.get(n,'0')) for n in ['x','y','width','height']])
    assert node.tag==S+'path' and not re.search('[AaHhVvQqCcSsTt]',node.get('d','')),ET.tostring(node)
    xy=list(map(float,re.findall(num,node.attrib['d'])))
    xx,yy=set(xy[::2]),set(xy[1::2])
    assert len(xx)==len(yy)==2
    return min(xx),min(yy),max(xx),max(yy)
def raster(root,text,clip):
    # Render a single label on transparent paper twice to count the covered ink.
    tile=ET.Element(root.tag,root.attrib)
    line=copy.deepcopy(text)
    if clip:
        defs=ET.SubElement(tile,S+'defs')
        rect=ET.SubElement(defs,S+'clipPath',id='cell')
        x0,y0,x1,y1=clip
        ET.SubElement(rect,S+'rect',x=str(x0),y=str(y0),width=str(x1-x0),height=str(y1-y0))
        ET.SubElement(tile,S+'g',{'clip-path':'url(#cell)'}).append(line)
    else:tile.append(line)
    done=subprocess.run(['rsvg-convert','--width','1080','--height','864'],input=ET.tostring(tile),capture_output=True,check=True,timeout=90)
    im=Image.open(io.BytesIO(done.stdout)).convert('RGBA')
    return round(sum(k*n for k,n in enumerate(im.getchannel('A').histogram()))/(255*9),3)
def read(svg,case,original=False,counts=False):
    root=ET.fromstring(svg)
    page=corners(*map(float,root.attrib['viewBox'].split()))
    parent={m:n for n in root.iter() for m in n}
    ids={n.get('id'):n for n in root.iter(S+'clipPath')}
    def clip(node):
        effective=page
        while node is not None:
            s=node.get('clip-path','')+' '+node.get('style','')
            m=re.search(r'url\(#([^)]+)\)',s)
            if m:
                group=ids[m[1]]
                assert len(group)==1
                box=rectangle(list(group)[0])
                effective=tuple((max if i<2 else min)(effective[i],box[i]) for i in range(4))
            node=parent.get(node)
        return effective if max(abs(a-b) for a,b in zip(effective,page))>.02 else None
    texts=[n for n in root.iter(S+'text') if ''.join(n.itertext()).strip()]
    out=[]
    for i,word in enumerate(words[case]):
        if original:
            t=texts[i]
            assert ''.join(t.itertext()).strip()==word
        else:
            possible=[t for t in texts if ''.join(t.itertext()).strip()==word]
            if len(possible)!=1:
                possible=[t for t in possible if any(c in t.get('style','').lower() for c in ['#8d421f','#a0387b'])]
            assert len(possible)==1,(case,word,len(possible))
            t=possible[0]
        c=clip(t)
        assert (c is not None)==(case!='cut-2'),(case,word,c)
        result={'word':word,'box':c}
        if counts:result.update(full=raster(root,t,None),shown=raster(root,t,c))
        out.append(result)
    return out
def same_clip(a,b):
    assert len(a)==len(b)
    dif=0
    for x,y in zip(a,b):
        assert x['word']==y['word']
        if x['box'] is None or y['box'] is None:
            assert x['box'] is y['box']
        else:dif=max(dif,*[abs(q-r) for q,r in zip(x['box'],y['box'])])
    assert dif<=.5,dif
    return round(dif,6)
def samples():
    records={}
    for case,spec in json.loads((HOME/'cases.json').read_bytes()).items():
        image=HOME/'reference'/(case+'.svg')
        assert spec['reference']==digest(image)
        a=read(image.read_bytes(),case,True,True)
        covered=[(m['word'],m['full'],m['shown']) for m in a if m['full']!=m['shown']]
        print(case,'clip',a[0]['box'],'ink full / shown',covered,flush=True)
        records[case]=a
    (HOME/'measured.json').write_text(json.dumps(records,indent=2))
if __name__=='__main__':samples()
