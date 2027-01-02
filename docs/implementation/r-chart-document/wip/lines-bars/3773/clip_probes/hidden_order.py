from pathlib import Path
import hashlib
import subprocess

from tavotto.rchart import drawing

front = '<text x="35" y="20" style="font-size: 12px; fill: #234165" textLength="28">Title</text>'
label = '<g clip-path="url(#panel)"><text x="35" y="20" style="font-size: 12px; fill: #cc1f36" textLength="28">Label</text></g>'
def scene(flip, style):
    body = (front + label) if flip else (label + front)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="100pt" height="80pt" viewBox="0 0 100 80">
    <defs><clipPath id="panel"><rect x="20" y="{style}" width="60" height="40"/></clipPath></defs>
    {body}
    </svg>"""
def render(svg):
    return subprocess.run(['rsvg-convert', '-w', '300', '-b', 'white'], input=svg.encode(), stdout=subprocess.PIPE,check=True).stdout
for top in [30,15]:
    a,b = (scene(swapped,top) for swapped in [False,True])
    ra,rb = map(render,(a,b))
    print(top,drawing._compare(*map(drawing.display,(a,b))),ra==rb,hashlib.sha256(ra).hexdigest(),hashlib.sha256(rb).hexdigest())
    for suffix,txt in [('a',a), ('b',b)]:
        Path(__file__).with_name(f'hidden-{top}-{suffix}.svg').write_text(txt)
