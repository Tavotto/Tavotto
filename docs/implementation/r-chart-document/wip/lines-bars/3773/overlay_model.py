from pathlib import Path
from tavotto.engine import chartprofile,svgchart
from tavotto.rendercore.svgcheck import parse_svg, strip_matplotlib_doctype
from tests.test_chart_model import legend_item, minimal_model
from tests.test_chart_series import BAR_FRAME
base=Path(__file__).resolve().parent/"overlay_model"
m=minimal_model()
m["axes"][0].update(rect=[31,21,232,160],xlim=[-.5,2.5],ylim=[-.5,4.5])
bar=m["series"][0]
bar.update(kind="bar",style=dict(facecolor="#326296",fill_opacity=.5))
m["series"].append(dict(bar,id="s2",node="points",kind="scatter",style=dict(color="#BD4730",marker="o",markersize=6)))
entry=dict(index=0,series="s1",label="pair",sample="series_style",overlay=["s2"])
legend=legend_item(entries=[entry],rect=[180,30,70,40],key_background=dict(color="#EBEBEB",inset=.1))
bar_key="axes_0.barseries_0"
point="axes_0.lines_0"
hide_bar=dict(gid=bar_key,prop="visible",value=False)
hide_point=dict(gid=point,prop="visible",value=False)
replace=dict(gid=bar_key+".bar_0",prop="facecolor",value="#CB7700")
change=dict(gid=point,prop="color",value="#B15566")
group=dict(gid=bar_key,prop="facecolor",value="#228835")
for name, patches in dict(first=[],bar=[hide_point],point=[hide_bar],none=[hide_bar,hide_point],repaint=[replace,change],colour=[group,change]).items():
 v=svgchart.scaffold_fragment(m,BAR_FRAME,render_profile=chartprofile.NATIVE_PROFILE,patches=patches,legend=[legend])
 path=base/(name+".svg")
 path.write_bytes(v["fragment"] if isinstance(v["fragment"],bytes) else v["fragment"].encode("UTF-8"))
 svg=parse_svg(strip_matplotlib_doctype(v["fragment"]))
 keys=[k for k in svg.iter() if k.get("id")=="axes_0.legend"]
 print(name, "legend",len(keys), [k.get("id") for k in svg.iter() if "legend" in k.get("id","")][:5],flush=True)
 for key in keys:
  print([(e.tag.split("}")[-1],e.get("style")) for e in key.iter() if "#" in e.get("style","")][:12],flush=True)
