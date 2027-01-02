from pathlib import Path
import sys,types,subprocess
import manifest, matplotlib
from matplotlib.figure import Figure
prior = types.ModuleType("prior_manifest")
prior.__file__=manifest.__file__
sys.modules[prior.__name__] = prior
src = subprocess.check_output(["git","show","490661134:src/tavotto/engine/manifest.py"])
exec(compile(src,prior.__file__,"exec"),prior.__dict__)
fig = Figure()
ax=fig.add_subplot()
count=0
print(matplotlib.__version__,manifest.__file__)
for collection in [fig.text, ax.text, ax.annotate]:
 for mode in ["default","anchor"]:
  for angle in [-180,-36.754,-20,0,18.451,90,180,340]:
   opts=dict(rotation=angle,rotation_mode=mode,fontsize=11,color='#246780')
   artist=collection("paired",(0.45,.285),**opts) if collection==ax.annotate else collection(.45,.285,"paired",**opts)
   got=manifest._text_fields(artist)
   old=prior._text_fields(artist)
   assert old==got, (collection,mode,angle)
   rotation = next(v["value"] for v in got if v["prop"]=="rotation")
   assert rotation == round(float(artist.get_rotation()),1)
   if angle==-20:print(collection.__name__,mode,angle,rotation)
   artist.remove()
   count+=1
print(count,"ordinary text, axes text and annotation field lists unchanged")
