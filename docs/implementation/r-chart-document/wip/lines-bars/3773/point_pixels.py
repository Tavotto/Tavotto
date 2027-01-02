"""Inspect type 3 and 4 symbols exactly halfway along their arms."""
from io import BytesIO
from pathlib import Path
import math, subprocess,sys
import xml.etree.ElementTree as ET
from PIL import Image

zoom = 8


def sample(path, points):
    data = subprocess.check_output(["rsvg-convert","-w",str(360*zoom),"-h",str(288*zoom),str(path)])
    img = Image.open(BytesIO(data)).convert("RGB")
    return [img.getpixel((round(x * zoom - .5),round(y * zoom - .5))) for x,y in points]


for scope in sys.argv[1:]:
    for name in ("plusink","crossink"):
        folder = Path(__file__).parent / scope / name
        source, drawn = folder / "source.svg", folder / "drawn.svg"
        if not source.is_file() or not drawn.is_file():
            print(scope, name, "missing", source.is_file(), drawn.is_file())
            continue
        points = set()
        for p in ET.parse(source).iter():
            if "#003366" not in p.get("style","").upper():
                continue
            if p.get("x1"):
                coords = [float(p.get(k)) for k in ("x1","y1","x2","y2")]
            elif p.get("points"):
                coords = list(map(float,p.get("points").replace(","," ").split()))
            else:
                continue
            if len(coords) != 4:
                continue
            a,b,c,d = coords
            if math.hypot(a-c,b-d) < 30:
                points.add((round((a+c)/2,2),round((b+d)/2,2)))
        assert points, name
        initial, current = sample(source,sorted(points)), sample(drawn,sorted(points))
        print(scope,name,"original",initial,"preview",current,
              "max component delta",max(abs(i-j) for u,v in zip(initial,current) for i,j in zip(u,v)))
