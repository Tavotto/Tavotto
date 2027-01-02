"""Inspect pixels squarely inside the R interval strokes, independent of shape matching."""
from io import BytesIO
from pathlib import Path
import subprocess,sys
import xml.etree.ElementTree as ET
from PIL import Image


def sample(path, xy):
    data = subprocess.check_output(["rsvg-convert","-w","1440","-h","1152",str(path)])
    img = Image.open(BytesIO(data)).convert("RGB")
    return [img.getpixel((round(x*4),round(y*4))) for x,y in xy]


for target in sys.argv[1:]:
    for name in ("doubleink","capink","repeatedink"):
        folder=Path(__file__).parent/target/name
        source,drawn=folder/"source.svg",folder/"drawn.svg"
        if not source.exists() or not drawn.exists():
            continue
        paths=[list(map(float,p.get("points").replace(","," ").split())) for p in ET.parse(source).iter()
            if p.get("points") and "#003366" in p.get("style","").upper()]
        if not paths:
            paths=[[float(p.get(k)) for k in ("x1","y1","x2","y2")] for p in ET.parse(source).iter()
                if p.get("x1") and "#003366" in p.get("style","").upper()]
        a,b,c,d=paths[0]
        if name=="doubleink":
            points=[(a+(c-a)*.25,b),(a+(c-a)*.75,b)]
        if name=="capink":
            points=[((a+c)*.5,b+1.5),(a+(c-a)*.25,b)]
        if name=="repeatedink":
            points=[(a,(b+d)*.5),(a,b*.75+d*.25)]
        initial=sample(source,points)
        current=sample(drawn,points)
        print(target,name,"original",initial,"preview",current,
              "max component delta",max(abs(i-j) for u,v in zip(initial,current) for i,j in zip(u,v)))
