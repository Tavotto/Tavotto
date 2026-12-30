"""The position of a guide's title is relative to the entire grid."""

import pytest

from tests.test_chartdoc_r import _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_bars import _paint
from tests.test_chartdoc_r_lines import _plot
from tests.test_chartdoc_r_multilayer import _round_trip


@pytest.mark.parametrize("side", ["top", "bottom", "left", "right"])
def test_title_position_is_relative_to_all_cells_including_the_left_labels(tmp_path, side):
    source = _plot(
        tmp_path,
        f"""
d <- data.frame(x=rep(c("A","B","C"),each=3),y=c(1,-2,3,5,4,NA,2,8,-1),
                g=rep(c("red","green","blue"),3))
p <- ggplot(d,aes(x,y,fill=g)) + geom_col(position="dodge",na.rm=TRUE) +
     guides(fill=guide_legend(ncol=2,reverse=TRUE)) + labs(fill="Dye") +
     theme(legend.text.position="left",legend.title.position="{side}",
           legend.key.height=grid::unit(.76,"cm"))
""",
    )
    opened, _ = _round_trip(source, [_paint()])
    grid = opened["chart"]["binding"]["legend"][0]["grid_layout"]
    assert grid["title"]["side"] == side and grid["label"]["side"] == "left"
