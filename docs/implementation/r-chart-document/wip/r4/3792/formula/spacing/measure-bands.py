from pathlib import Path
import os,json,io
from matplotlib.backends.backend_svg import RendererSVG
from matplotlib.text import Text
from tavotto.engine import mixedtext,bridgeboot
q=Path(os.environ["Q"])
base=json.load(open(q/"write-before"/"b.json"))["chart"]["model"]
assert base["default_fontfamily"]=="Noto Sans"
story=base["texts"][0]
layout=base["math_layout"]
em=story["fontsize"]
print(em,layout)
bridgeboot.load_render_modules()
renderer=RendererSVG(360,288,io.StringIO())
art=Text(0,0,'x',fontsize=em,family=base["default_fontfamily"])
def measure(expr):
    if "$" not in expr:
        a=renderer.get_text_width_height_descent("M",art.get_fontproperties(),False)
        return a[1],0
    rows=mixedtext.math_runs(expr,layout["script_size"],layout["script_shift"],drop=layout["subscript_shift"],paired_drop=layout["paired_subscript_shift"])
    above=below=0
    for run in rows[0]:
        prop=mixedtext._run_prop(art,run)
        _,h,d=renderer.get_text_width_height_descent(run["text"],prop,False)
        rise=run.get("rise",0)*em
        above=max(above,h-d+rise)
        below=max(below,d-rise)
    return above,below
old=measure(story["text"])
for word,trueA,trueD in [(r"x$^{\mathrm{n}}$",11.7641,0),("x$^{3}$",13.4057,0),(r"x$^{\mathrm{g}}$",11.7641,0),(r"x$^{\mathrm{m}}$",11.7641,0),("x$_{2}$",7.0704,2.7259),("Plain title",9.4176,0)]:
    a,d=measure(word)
    da=a-old[0];db=a+d-sum(old)
    print(word,"A,D",round(a,4),round(d,4),"ΔA,Δ(A+D)",round(da,4),round(db,4),"difference",round(da-trueA+11.7641,4),round(db-trueA-trueD+11.7641,4))
