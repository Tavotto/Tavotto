from tests.test_chart_clipped_text import _draw,_model
from tavotto import chartdoc
m = _model()
m["texts"][0].update(x=15, y=-5)
for rotation in (0,-20,90,33):
 edit=dict(gid="fig.texts_0",prop="rotation",value=rotation)
 view=_draw(m,edit)
 print(rotation, chartdoc._measured_fields(view)["fig.texts_0"]["rotation"],chartdoc._unapplied([edit],view))
