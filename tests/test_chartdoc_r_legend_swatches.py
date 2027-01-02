"""The data glyph owns its slot even if the tile below it has identical ink."""

import subprocess

import pytest

from tavotto import chartdoc, chartdoc_r
from tavotto.engine import rlocate
from tavotto.rchart import legend
from tests.test_chartdoc_r import _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_bars import _paint
from tests.test_chartdoc_r_legends import _assert_key_owners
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
    _, (piece,) = legend.split(
        (tmp_path / "source.svg").read_text(encoding="utf-8"), [guide], source=True
    )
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
    _assert_key_owners(tmp_path)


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


@pytest.mark.parametrize(
    "glyph,fill,width",
    [
        ("", "fill=NA", 0.85),
        ("+ geom_point(shape=21,position=position_dodge(.9))", 'fill="#F8766D"', 0.5),
    ],
    ids=["empty-tile", "tile-under-point-and-bar"],
)
def test_a_tile_keeps_its_edge_when_the_sample_changes(tmp_path, glyph, fill, width):
    source = _plot(
        tmp_path,
        _DATA
        + f"""
p <- p + geom_col(position="dodge",colour="#214456") {glyph} +
     theme(legend.key=element_rect({fill},colour="#778899",linewidth={width}))
""",
    )
    opened, _ = _round_trip(source, [_paint()])
    tile = opened["chart"]["binding"]["legend"][0]["key_background"]
    assert tile["edge"]["color"] == "#778899"
    assert tile["edge"]["width"] == pytest.approx(width * 72.27 / 25.4 * 0.75)
    for stem in ("a", "b", "c"):
        _, (piece,) = legend.split((tmp_path / f"{stem}.svg").read_text(encoding="utf-8"), [{}])
        assert sum(edge.startswith("#778899") for _, edge, *_ in legend.paint(piece)) == 2
        assert sum(edge.startswith("#214456") for _, edge, *_ in legend.paint(piece)) == 2


def test_a_dashed_tile_is_not_replaced_by_a_solid_edge(tmp_path):
    source = _plot(
        tmp_path,
        _DATA
        + """
p <- p + geom_col(position="dodge") +
     theme(legend.key=element_rect(fill=NA,colour="#778899",linetype=2))
""",
    )
    original = source.read_bytes()
    out = tmp_path / "refused.json"
    result = chartdoc.open_source(source, out)
    assert not result["ok"] and result["code"] == "r_dashed_line"
    assert not out.exists() and source.read_bytes() == original


def test_one_hollow_histogram_bin_is_not_filled_by_the_series_ink(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(v=c(.2,.6,1.2,2.2,2.4,3.5))
p <- ggplot(d,aes(v)) + geom_histogram(binwidth=1,boundary=0,colour="#214456",
                                       fill=c("#5A9F43",NA,"#5A9F43","#5A9F43"))
""",
    )
    _round_trip(
        source,
        [_paint("axes_0.barseries_0.bar_0")],
        """b <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(identical(b$fill,c("#34785B",NA,"#5A9F43","#5A9F43")),b$count[2] == 1,
          b$colour[2] == "#214456")""",
    )
    for stem in ("a", "b", "c"):
        assert _bar_style(tmp_path, stem, "axes_0.barseries_0.bar_1") == (None, "#214456")


@pytest.mark.parametrize("last", ['"H"', "NA_character_"])
def test_one_hollow_stack_segment_keeps_its_own_fill_and_group(tmp_path, last):
    source = _plot(
        tmp_path,
        f"""
d <- data.frame(x=rep(letters[1:3],each=2),v=c(3,1,-2,4,5,3),g=c("A","B","A","B","A",{last}))
p <- ggplot(d,aes(x,v,fill=g)) + geom_col(colour="#214456") +
     scale_fill_manual(values=c(A="#5A9F43",B="#C95567",H=NA),na.value=NA)
""",
    )
    _round_trip(
        source,
        [_paint()],
        """b <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(identical(which(is.na(b$fill)),6L),b$colour[6]=="#214456",
          identical(which(b$fill=="#34785B"),c(1L,3L,5L)))""",
    )
    for stem in ("a", "b", "c"):
        assert _bar_style(tmp_path, stem, "axes_0.barseries_2.bar_0") == (None, "#214456")
    if last == "NA_character_":
        for colour in ("NA", '"grey50"'):
            _check_changed_scale(tmp_path, colour)


def _check_changed_scale(tmp_path, colour):
    # The layer edit helper is used for a scale with a missing group.

    # A working copy can later be run against a changed scale. If A now
    # has the same ink as the missing value, it may no longer be
    # picked out by comparing colours, even though the name still exists.
    copy = (tmp_path / "copy.R").read_text(encoding="utf-8")
    assert "tavotto_layer_bar(" in copy
    ambiguous = tmp_path / ("changed-scale.R" if colour == "NA" else "changed-grey.R")
    code = copy.replace('A="#5A9F43"', f"A={colour}").replace("na.value=NA", f"na.value={colour}")
    ambiguous.write_text(code, encoding="utf-8")
    run = subprocess.run(
        [rlocate.find_rscript(), "--vanilla", str(ambiguous)],
        cwd=tmp_path,
        capture_output=True,
        timeout=120,
    )
    assert run.returncode != 0 and "要改的柱认不准" in run.stderr.decode("utf-8")


@pytest.mark.parametrize(
    "last,colour",
    [('"H"', "NA"), ("NA_character_", "NA"), ("NA_character_", '"grey50"')],
)
def test_groups_with_the_same_fill_are_not_one_editable_group(tmp_path, last, colour):
    source = _plot(
        tmp_path,
        f"""
d <- data.frame(x=rep(letters[1:3],each=2),v=c(3,1,-2,4,5,3),g=c("A","B","A","B","A",{last}))
p <- ggplot(d,aes(x,v,fill=g)) + geom_col(colour="#214456") +
     scale_fill_manual(values=c(A={colour},B="#C95567",H=NA),na.value={colour})
""",
    )
    original = source.read_bytes()
    out = tmp_path / "refused.json"
    result = chartdoc.open_source(source, out)
    assert not result["ok"] and result["code"] == "r_shared_group_colour"
    assert not out.exists() and source.read_bytes() == original


def _bar_style(folder, name, gid):
    from xml.etree import ElementTree as ET

    root = ET.fromstring((folder / f"{name}.svg").read_bytes())
    path = root.find(f".//*[@id='{gid}']//{{*}}path")
    style = dict(
        rule.strip().split(": ", 1) for rule in path.get("style").split(";") if rule.strip()
    )
    return None if style["fill"] == "none" else style["fill"].upper(), style["stroke"].upper()
