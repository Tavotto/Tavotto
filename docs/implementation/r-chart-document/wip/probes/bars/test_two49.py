from tests.test_chartdoc_r import _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_bars import _plot,_paint
from tests.test_chartdoc_r_multilayer import _round_trip
import pytest
_GROUP='axes_0.barseries_1'
@pytest.mark.parametrize('extras', ['', ' + coord_flip()'], ids=['vertical','horizontal'])
def test_recolor_a_whole_group_and_one_surviving_rectangle(tmp_path, extras):
    source=_plot(tmp_path,
        'x=c("C","B","C","B","B"),y=c(3,NA,7,5,4),g=c("B","B","A","A","B")',
        'aes(x,y,fill=g)) + geom_col(position="identity",na.rm=TRUE,colour="#122438")'+extras)
    opened,records=_round_trip(
        source, [_paint(_GROUP,'#B73729'),_paint(_GROUP+'.bar_1')],
        '''b <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(nrow(b)==5L,is.na(b$y[2]),b$fill[1]=="#B73729",
          identical(which(b$fill=="#34785B"),5L),b$fill[3]==b$fill[4],
          !b$fill[3] %in% c("#B73729","#34785B"))''')
    assert next(r for r in records if r["object"].endswith(".bar_1"))["locators"]==[dict(category="B",group="B",row=5)]
    assert [s["row_order"]["rows"] for s in opened["chart"]["model"]["series"]]==[[1,2],[0,3]]
