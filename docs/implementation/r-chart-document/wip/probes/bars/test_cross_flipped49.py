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


@pytest.mark.parametrize("extras",[
    ' + theme_classic() + guides(fill=guide_legend(reverse=TRUE)) + theme(legend.position="bottom")',
    ' + coord_flip() + theme_bw() + theme(legend.position="none")',
],ids=['reverse_bottom','hidden_flipped'])
def test_coincident_jitter_with_an_unused_bar_and_empty_group(tmp_path,extras):
    source=_plot(tmp_path, """
d <- data.frame(x=c("C","B","C","B","B"),y=c(3,NA,7,5,4),
                g=factor(c("B","B","A","A","B"),levels=c("A","B")))
z <- data.frame(x=c("C","C","C","B","B","C","B"),y=c(NA,2,2,3,3,1,NA),
                k=factor(c("C","A","B","B","A","B","C"),levels=c("A","B","C")))
p <- ggplot(d,aes(x,y)) +
   geom_col(aes(fill=g),position="identity",colour="#122438",linewidth=.65,na.rm=TRUE) +
   geom_point(data=z,aes(group=k),position=position_jitter(width=1e-6,height=1e-6,seed=71L),
              colour="blue",alpha=.6,size=5,na.rm=TRUE)
""".rstrip()+extras)
    opened,records=_round_trip(source, [_paint(_B+".bar_1"),_edit(1,"color","#903437")],
        """d <- ggplot_build(printed[[1]])$data
stopifnot(length(d)==2L,nrow(d[[1]])==5L,nrow(d[[2]])==7L,
          identical(which(d[[1]]$fill=="#34785B"),5L),
          all(d[[1]]$colour=="#122438"),is.na(d[[1]]$y[2]),
          identical(which(d[[2]]$colour=="#903437"),c(3L,4L,6L)),
          all(d[[2]]$colour[c(1,2,5,7)]=="blue"),
          identical(which(is.na(d[[2]]$y)),c(1L,7L)))""")
    assert len(records)==2 and [r["layer"] for r in records]==[1,2]
    assert records[0]["locators"]==[dict(category="B",group="B",row=5)]
    painted=[_B+".bar_0",_A+".bar_0",_A+".bar_1",_B+".bar_1"]
    origin=opened["chart"]["model"]["series"]
    for stem in ("a","b","c","undo-1"):
        model=json.loads((tmp_path/(stem+".json")).read_bytes())["chart"]["model"]
        ss=model["series"]
        assert [s["kind"] for s in ss]==["bar","bar","scatter","scatter","scatter"]
        assert [s["id"] for s in ss]==[s["id"] for s in origin]
        assert all("point_offsets" not in s for s in ss[:2])
        for n, rows in enumerate(([1,2],[0,3],[1,4],[2,3,5],[0,6])):
            assert ss[n]["row_order"]==dict(group=ss[0 if n<2 else 2]["id"],rows=rows)
            if n>=2:
                offsets=ss[n]["point_offsets"]
                assert len(offsets)==len(rows)
                for left,right in zip(origin[n]["point_offsets"],offsets,strict=True):
                    assert left==pytest.approx(right,abs=1e-9)
        horizontal = "coord_flip()" in extras
        assert (ss[0].get("orientation")=="horizontal")==horizontal
        value,category=("x","y") if horizontal else ("y","x")
        assert model["dataset"]["columns"][ss[-1][value]]==["",""]
        assert model["dataset"]["columns"][ss[-1][category]]==[2,1]
        offsets=ss[-1]["point_offsets"]
        assert all(row["xy".index(value)]==0 for row in offsets)
        assert all(0<abs(row["xy".index(category)])<=1e-6 for row in offsets)
        root=ET.parse(tmp_path/(stem+".svg"))
        assert [n.get("id") for n in root.iter() if n.get("id") in painted]==painted
        targets={obj["id"] for obj in chartdoc.objects(tmp_path/(stem+".json"))}
        assert {_A,_B,_PA,_PB,*painted}<=targets
    _,found=chartdoc_r.draft(source)
    image=(tmp_path/"a.svg").read_text(encoding="utf-8")
    assert not layers.verify(found,image,legend.left_edge(found))
    bad=image.replace(painted[0],painted[-1])
    assert bad!=image and layers.verify(found,bad,legend.left_edge(found))==[{"code":"bars"}]
