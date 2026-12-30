"""Discrete guides follow their original series, even when some keys are hidden."""

import json

import pytest

from tavotto import chartdoc
from tests.test_chartdoc_r import _renderer as _renderer, _script, pytestmark as pytestmark
from tests.test_chartdoc_r_bars import _paint
from tests.test_chartdoc_r_lines import _edit, _plot
from tests.test_chartdoc_r_multilayer import _round_trip


@pytest.mark.parametrize(
    "theme,background",
    [("theme_bw()", "#FFFFFF"), ("theme_bw() + theme(legend.key=element_blank())", "none")],
    ids=["white", "blank"],
)
def test_next_key_can_cover_the_edge_of_a_large_point(tmp_path, theme, background):
    source = _plot(
        tmp_path,
        f"""
d <- data.frame(x=c(1,2,1,2), y=c(2,5,2,6), g=c("A","A","B","B"))
p <- ggplot(d,aes(x,y,colour=g)) + geom_point(size=5) + {theme}
""",
    )
    # The outline extends below A's cell. B's opaque backing hides part of
    # it, but a blank cell leaves the rim visible against the paper.
    opened, records = _round_trip(source, [_edit(0, "markersize", 18)])
    assert records[0]["writable"]
    for doc in (opened, json.loads((tmp_path / "c.json").read_bytes())):
        assert doc["chart"]["binding"]["legend"][0]["key_background"]["color"] == background


def _entries(document):
    return [
        row
        for legend in document["chart"]["binding"].get("legend", [])
        for row in legend["entries"]
    ]


@pytest.mark.parametrize(
    "extra, shown",
    [
        (' + guides(fill = "none")', []),
        (' + scale_fill_discrete(guide = "none")', []),
        (' + theme(legend.position = "none")', []),
        (' + scale_fill_discrete(breaks = c("treat", "ctrl"))', ["g2", "g1"]),
        (' + scale_fill_discrete(breaks = "treat")', ["g2"]),
        (' + scale_fill_discrete(breaks = "ctrl")', ["g1"]),
    ],
    ids=["guides", "scale", "position", "reordered", "omit-edited", "keep-edited"],
)
def test_bar_group_keeps_its_id_regardless_of_the_displayed_breaks(tmp_path, extra, shown):
    opened, records = _round_trip(
        _script(tmp_path, extra),
        [_paint()],
        """bars <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(all(bars$fill[1:3] == "#34785B"), all(bars$fill[4:6] != "#34785B"))""",
    )
    assert records[0]["writable"] and {x["group"] for x in records[0]["locators"]} == {"ctrl"}
    for doc in (opened, json.loads((tmp_path / "c.json").read_bytes())):
        assert [s["id"] for s in doc["chart"]["model"]["series"]] == ["g1", "g2"]
        assert [row["series"] for row in _entries(doc)] == shown


@pytest.mark.parametrize(
    "extra, shown",
    [
        ('scale_colour_discrete(guide="none")', []),
        ('theme(legend.position="none")', []),
        ('scale_colour_discrete(breaks=c("C","A"))', ["C", "A"]),
    ],
    ids=["scale", "theme", "subset"],
)
def test_points_keep_group_edits_at_categorical_positions(tmp_path, extra, shown):
    source = _plot(
        tmp_path,
        f"""
d <- data.frame(x=rep(c("x","y"),3),y=c(1,2,-4,1,3,NA),g=rep(LETTERS[1:3],each=2))
p <- ggplot(d,aes(x,y,colour=g)) + geom_point(na.rm=TRUE) + {extra}
""",
    )
    level = 2 if shown else 1
    opened, records = _round_trip(
        source,
        [_edit(level, "color", "#558822")],
        """points <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(identical(which(points$colour == "#558822"), 3:4))""",
    )
    assert records[0]["writable"]
    assert [e["label"] for e in _entries(opened)] == shown


def test_key_dimensions_in_centimetres_preserve_the_row_spacing(tmp_path):
    source = _script(
        tmp_path,
        ' + theme(legend.key.width=unit(.9,"cm"),legend.key.height=unit(.65,"cm"))',
    )
    _round_trip(source, [_paint()])


def test_a_key_without_any_drawable_points_has_no_series(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=1:3, y=c(1, 2, NA), g=c("one", "one", "two"))
p <- ggplot(d,aes(x,y,colour=g)) + geom_point(na.rm=TRUE)
""",
    )
    original = source.read_bytes()
    target = tmp_path / "d.json"
    result = chartdoc.open_source(source, target)
    assert not result["ok"] and result["code"] == "r_legend_subset"
    assert source.read_bytes() == original and not target.exists()
