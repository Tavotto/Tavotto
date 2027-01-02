"""True authored R sources and original R3 replay harness. Avoid guessed or reordered metrics."""
import json,os,hashlib,sys
from pathlib import Path
import pytest
from tavotto import chartdoc, chartdoc_r
from tavotto.rchart import labels,legend,svg,layers,drawing,Refusal
from tests.test_chartdoc_r import _ok,_renderer as _renderer,pytestmark as pytestmark
from tests.test_chartdoc_r_multilayer import _round_trip
from tests.test_chartdoc_r_bars import _paint
a=Path(os.environ["A"])
kit=a/'order-tests/rx52-order'
selected=os.environ['ORDER_CASE']
root=Path(os.environ["folder"])
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def test_guides_at_different_points_in_the_text_stream(tmp_path):
    case=kit/selected
    s=tmp_path/'plot.R'
    s.write_bytes((case/'plot.R').read_bytes())
    sample=3 if selected=='top-caption' else 1
    edits=[_paint(),dict(object=f"fig.texts_{sample+1}",prop="text",value="Second")]
    reference=sha(s)
    orig,records=_round_trip(s,edits,
        """z <- ggplot_build(printed[[1]])$data
stopifnot(identical(which(z[[1]]$fill=="#34785B"),c(1L,4L)),
          identical(z[[2]]$label,c("AA","Second",NA,"D")))
""",measure_labels=True)
    assert sha(s)==reference
    assert all(r["writable"] for r in records)
    ids=[x['id'] for x in orig['chart']['model']['texts']]
    assert ids[sample:]==['l2_label1','l2_label2','l2_label4']
    assert len(orig['chart']['binding']['legend'])==1
    check=tmp_path/'a.svg'
    out=dict(source=reference,before=sha(check),after=sha(tmp_path/'b.svg'),reopened=sha(tmp_path/'c.svg'),words=ids)
    old=json.loads((a/'order-tests/rx52-control-r4/status.json').read_bytes())[selected]
    assert reference==old['source']
    out["same_as_legend_tip"]=out['before']==old['svg']
    (root/'check.json').write_text(json.dumps(out,sort_keys=True),encoding='utf-8')
    for name in ['a.json','b.json','c.json','a.svg','b.svg','c.svg','copy.R','redrawn.svg','label-ink.json']:
        (root/name).write_bytes((tmp_path/name).read_bytes())
