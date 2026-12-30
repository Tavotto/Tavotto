"""The data glyph owns its slot even if the tile below it has identical ink."""

import pytest

from tavotto import chartdoc, chartdoc_r
from tavotto.rchart import legend
from tests.test_chartdoc_r import _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_bars import _paint
from tests.test_chartdoc_r_lines import _edit, _plot
from tests.test_chartdoc_r_multilayer import _round_trip

_DATA = """
d <- data.frame(x=rep(c("A","B","C"),each=2),y=c(2,3,-1,4,5,6),g=rep(c("C","S"),3))
p <- ggplot(d,aes(x,y,fill=g))
"""


@pytest.mark.parametrize("first", ['"transparent"', "NA_character_"])
def test_a_hollow_group_keeps_its_own_outline_and_swatch(tmp_path, first):
    source = _plot(
        tmp_path,
        _DATA
        + f"""
p <- p + geom_col(position="dodge",colour="#214456") +
     scale_fill_manual(values=c(C={first},S="#CD3445"),na.value=NA)
""",
    )
    opened, _ = _round_trip(
        source,
        [_paint()],
        """m <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(identical(which(m$fill=="#34785B"),c(1L,3L,5L)), all(m$colour=="#214456"))""",
    )
    assert [s["style"]["facecolor"] for s in opened["chart"]["model"]["series"]] == [
        "none",
        "#CD3445",
    ]
    _, (piece,) = legend.split((tmp_path / "a.svg").read_text("utf-8"), [{}])
    boxes = legend._swatches(piece, [("g1", "none"), ("g2", "#CD3445")], 0)
    assert len(boxes["keys"]) == 2
    assert [ink for ink, _ in boxes["key_edges"].values()] == ["#214456"] * 2


@pytest.mark.parametrize("glyph", ['colour="#214456"', 'key_glyph="rect"'])
def test_the_first_rectangle_in_the_glyph_is_not_its_tile(tmp_path, glyph):
    source = _plot(
        tmp_path,
        _DATA
        + f"""
p <- p + geom_col(position="dodge",{glyph}) +
     geom_point(shape=21,colour="#004477",size=2.5,position=position_dodge(.9)) +
     theme(legend.key=element_rect(fill="#F8766D",colour=NA))
""",
    )
    facts = chartdoc_r._run(source, tmp_path)
    (guide,) = facts["guides"]
    _, (piece,) = legend.split((tmp_path / "source.svg").read_text(), [guide], source=True)
    names = [("g1", "#F8766D"), ("g2", "#00BFC4")]
    marks = legend._swatches(piece, names, 0, guide["swatches"])
    assert list(marks["keys"]) == names
    # The two tiles have the same colour as C. Neither has an outline.
    tiles = legend._swatches(piece, names, 0, [i - 1 for i in guide["swatches"]])
    assert list(tiles["keys"]) == names[:1]
    assert not tiles["key_edges"]["g1"]
    if "colour" in glyph:
        assert marks["key_edges"]["g1"][0] == "#214456"
        assert marks["keys"][names[0]][0] > tiles["keys"][names[0]][0]
    opened, _ = _round_trip(source, [_edit(0, "markersize", 9)])
    first = opened["chart"]["binding"]["legend"][0]["entries"][0]
    assert first["series"] == "g1" and first["overlay"] == ["l2_g1"]


def test_pointrange_reads_both_palettes_in_their_own_order(tmp_path):
    source = _plot(
        tmp_path,
        _DATA
        + """
p <- p + geom_col(position="dodge") +
     geom_pointrange(aes(ymin=y-.3,ymax=y+.4,colour=g),shape=21,position=position_dodge(.9)) +
     scale_colour_manual(values=c(S="#557755",C="#226688"))
""",
    )
    opened, _ = _round_trip(
        source,
        [_edit(0, "color", "#336688")],
        """m <- ggplot_build(printed[[1]])$data[[2]]
stopifnot(identical(which(m$colour=="#336688"),c(1L,3L,5L)),
          identical(which(m$fill=="#F8766D"),c(1L,3L,5L)))""",
    )
    first = opened["chart"]["binding"]["legend"][0]["entries"][0]
    assert first["overlay"] == ["l2_g1", "l2_g2"]


def test_an_independent_fill_mapping_cannot_be_dropped(tmp_path):
    source = _plot(
        tmp_path,
        _DATA
        + """
p <- p + geom_col(position="dodge") +
     geom_pointrange(aes(ymin=y-.3,ymax=y+.4,colour=x),shape=21,position=position_dodge(.9))
""",
    )
    original = source.read_bytes()
    out = tmp_path / "refused.json"
    result = chartdoc.open_source(source, out)
    assert not result["ok"] and result["code"] == "r_interval_style"
    assert not out.exists() and source.read_bytes() == original
