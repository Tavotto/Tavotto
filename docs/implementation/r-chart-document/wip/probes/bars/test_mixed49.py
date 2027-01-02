"""Both row groups in one figure. Standalone, against the isolated three-tip index only."""
import json
from pathlib import Path
from xml.etree import ElementTree as ET
import pytest
from tavotto import chartdoc, chartdoc_r
from tavotto.rchart import layers, legend
from tests.test_chartdoc_r import _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_multilayer import _round_trip
from tests.test_chartdoc_r_bars import _paint
from tests.test_chartdoc_r_lines import _edit, _plot

_A = 'axes_0.barseries_0'
_B = 'axes_0.barseries_1'
_PA = 'axes_0.lines_0'
_PB = 'axes_0.lines_1'

@pytest.mark.parametrize('flip',[False, True])
def test_bar_and_seeded_offsets_preserve_independent_identities(tmp_path,flip):
    source=_plot(tmp_path, """
d <- data.frame(x=c("C","B","C","B"), y=c(3,5,7,4),
                g=factor(c("B","A","A","B"),levels=c("A","B")))
p <- ggplot(d,aes(x,y)) +
   geom_col(aes(fill=g),position="stack",colour="#122438",linewidth=.65) +
   geom_point(aes(group=g),position=position_jitter(width=.04,height=.03,seed=71L),
              colour="blue",alpha=.8,size=3.5)
""" + ('p <- p + coord_flip()\n' if flip else ''))
    opened,records=_round_trip(source, [_paint(_B+'.bar_0'),_edit(0,'color','#903437')],
        """d <- ggplot_build(printed[[1]])$data
stopifnot(length(d)==2L,nrow(d[[1]])==4L,nrow(d[[2]])==4L,
          identical(which(d[[1]]$fill=="#34785B"),1L),
          all(d[[1]]$colour=="#122438"),d[[1]]$x[1]==2,
          identical(which(d[[2]]$colour=="#903437"),c(2L,3L)),
          all(d[[2]]$colour[c(1,4)]=="blue"))""")
    assert len(records)==2 and [r["layer"] for r in records]==[1,2]
    assert records[0]["locators"] == [dict(category="C",group="B")]
    painted=[_B+".bar_0",_A+".bar_0",_A+".bar_1",_B+".bar_1"]
    origin=opened["chart"]["model"]["series"]
    seen=None
    for stem in ("a","b","c","undo-1"):
        model=json.loads((tmp_path/(stem+".json")).read_bytes())["chart"]["model"]
        ss=model["series"]
        assert [s["kind"] for s in ss]==["bar","bar","scatter","scatter"]
        assert [s["id"] for s in ss]==[s["id"] for s in origin]
        assert all("point_offsets" not in s for s in ss[:2])
        for j in (0,2):
            assert ss[j]["row_order"]==dict(group=ss[j]["id"],rows=[1,2])
            assert ss[j+1]["row_order"]==dict(group=ss[j]["id"],rows=[0,3])
        offsets=[s["point_offsets"] for s in ss[2:]]
        assert all(len(rows)==2 for rows in offsets) and any(float(x)!=0 and float(y)!=0 for rows in offsets for x,y in rows)
        if seen is not None:
            for before,after in zip(seen,offsets,strict=True):
                for left,right in zip(before,after,strict=True):
                    assert left==pytest.approx(right,abs=1e-9)
        else:
            seen=offsets
        root=ET.parse(tmp_path/(stem+".svg"))
        assert [n.get("id") for n in root.iter() if n.get("id") in painted]==painted
        targets={obj["id"] for obj in chartdoc.objects(tmp_path/(stem+".json"))}
        assert {_A,_B,_PA,_PB,*painted}<=targets
    _,found=chartdoc_r.draft(source)
    image=(tmp_path/"a.svg").read_text(encoding="utf-8")
    assert not layers.verify(found,image,legend.left_edge(found))
    faulty=image.replace(painted[0],"#temp").replace(painted[-1],painted[0]).replace("#temp",painted[-1])
    assert faulty!=image and layers.verify(found,faulty,legend.left_edge(found))==[{"code":"bars"}]
