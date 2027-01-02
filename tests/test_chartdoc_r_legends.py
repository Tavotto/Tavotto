"""Discrete guides follow their original series, even when some keys are hidden."""

import json
from xml.etree import ElementTree as ET

import pytest

from tavotto import chartdoc, chartdoc_r
from tavotto.rchart.svg import landmarks
from tests.test_chartdoc_r import _renderer as _renderer, _script, _title, pytestmark as pytestmark
from tests.test_chartdoc_r_bars import _paint
from tests.test_chartdoc_r_lines import _edit, _plot
from tests.test_chartdoc_r_multilayer import _round_trip


def _assert_key_owners(folder):
    """Every visible key, including its backing and overlays, has one owner."""
    for name in ("a", "b", "undo-0", "c"):
        path = folder / f"{name}.json"
        doc = json.loads(path.read_bytes())
        (legend,) = doc["chart"]["binding"]["legend"]
        objects = {
            item["series_id"]: item["legend_svg_ids"]
            for item in chartdoc.objects(path)
            if item["type"] == "series"
        }
        painted = ET.fromstring(path.with_suffix(".svg").read_bytes())
        group = painted.find(".//*[@id='axes_0.legend']")
        cells = {n.get("id"): n for n in group if n.get("id", "").endswith(".key")}
        assert len(cells) == len(legend["entries"])
        for row in legend["entries"]:
            cell = cells[f"axes_0.legend.texts_{row['index']}.key"]
            parts = [part.get("id") for part in cell if part.get("id")]
            assert parts and parts == objects[row["series"]]
        claimed = [part for ids in objects.values() for part in ids]
        assert len(set(claimed)) == len(claimed)
        assert set(claimed) == {
            part.get("id") for cell in cells.values() for part in cell if part.get("id")
        }


@pytest.mark.parametrize("layout", ["ncol=2,byrow=FALSE", "ncol=2,byrow=TRUE", "nrow=1"])
def test_bottom_shape_keys_keep_device_order_even_when_centres_round_differently(tmp_path, layout):
    source = _plot(
        tmp_path,
        f"""
d <- data.frame(u=rep(3:5,4), score=c(8,5,2,9,1,3,0,1,5,3,4,3),
                grade=rep(c("Control","New","Local","Other"),each=3))
p <- ggplot(d,aes(u,score,shape=grade)) + geom_point(size=2.8) +
     guides(shape=guide_legend({layout})) +
     theme(legend.position="bottom",legend.text.position="top",legend.title.position="right")
pdf.options(width=5.7,height=3.4)
""",
    )
    opened, _ = _round_trip(
        source,
        [_edit(1, "marker", "s")],
        "stopifnot(isTRUE(all.equal(unname(size), c(5.7,3.4))))",
    )
    (key,) = opened["chart"]["binding"]["legend"]
    assert [entry["label"] for entry in key["entries"]] == ["Control", "Local", "New", "Other"]
    assert key["grid_layout"]["by_row"] == (layout != "ncol=2,byrow=FALSE")
    _assert_key_owners(tmp_path)


@pytest.mark.parametrize(
    "theme,background",
    [("theme_bw()", "#FFFFFF"), ("theme_bw() + theme(legend.key=element_blank())", "none")],
    ids=["white", "blank"],
)
@pytest.mark.parametrize(
    "data",
    ["x=c(1,2,1,2), y=c(2,5,2,6)", "x=c(1,2,3,4), y=c(2,5,1,6)"],
    ids=["overlap", "r1"],
)
def test_next_key_can_cover_the_edge_of_a_large_point(tmp_path, theme, background, data):
    source = _plot(
        tmp_path,
        f"""
d <- data.frame({data}, g=c("A","A","B","B"))
p <- ggplot(d,aes(x,y,colour=g)) + geom_point(size=5) + {theme}
""",
    )
    # The outline extends below A's cell. B's opaque backing hides part of
    # it, but a blank cell leaves the rim visible against the paper.
    opened, records = _round_trip(source, [_edit(0, "markersize", 18)])
    assert records[0]["writable"]
    for doc in (opened, json.loads((tmp_path / "c.json").read_bytes())):
        assert doc["chart"]["binding"]["legend"][0]["key_background"]["color"] == background
    _assert_key_owners(tmp_path)


def _entries(document):
    return [
        row
        for legend in document["chart"]["binding"].get("legend", [])
        for row in legend["entries"]
    ]


def test_an_off_page_center_belongs_to_the_group_not_the_right_legend(tmp_path):
    # Check the reader before any renderer gets to clip or omit the points.
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=c(-3,-3,0,0,5,5,6,8,8,19,21,NA),
                v=c(2,2,-3,-3,6,6,4,5,5,4,3,-1),
                g=factor(rep(c("B","A"),6), levels=c("A","B")))
p <- ggplot(d,aes(x,v,colour=g)) + geom_point(na.rm=TRUE,size=3.8) +
     coord_cartesian(xlim=c(0,10),ylim=c(0,10),expand=FALSE) + theme_bw()
""",
    )
    before = source.read_bytes()
    _, draft = chartdoc_r.draft(source)
    (guide,) = draft["legends"]
    assert [e["label"] for e in guide["entries"]] == ["A", "B"]
    assert len(draft["source_keys"][0]) == 2
    dots = draft["source_primitives"]
    assert len(dots) == 11 and all(d.kind == "circle" for d in dots)
    assert sum(d.points[0] > draft["page"]["width_pt"] for d in dots) == 2
    assert source.read_bytes() == before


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
        ("scale_colour_discrete()", ["A", "B", "C"]),
    ],
    ids=["scale", "theme", "subset", "all"],
)
def test_points_keep_group_edits_at_categorical_positions(tmp_path, extra, shown):
    source = _plot(
        tmp_path,
        f"""
d <- data.frame(x=rep(c("x","y"),3),y=c(1,2,-4,1,3,NA),g=rep(LETTERS[1:3],each=2))
p <- ggplot(d,aes(x,y,colour=g)) + geom_point(na.rm=TRUE) + {extra}
""",
    )
    opened, records = _round_trip(
        source,
        [_edit(1, "color", "#558822")],
        """points <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(identical(which(points$colour == "#558822"), 3:4))""",
    )
    assert records[0]["writable"]
    assert [e["label"] for e in _entries(opened)] == shown
    if shown:
        _assert_key_owners(tmp_path)


def test_key_dimensions_in_centimetres_preserve_the_row_spacing(tmp_path):
    source = _script(
        tmp_path,
        ' + theme(legend.key.width=unit(.9,"cm"),legend.key.height=unit(.65,"cm"))',
    )
    _round_trip(source, [_paint()])


@pytest.mark.parametrize("labels", [("Control\nsample", "treat"), ("a\nb", "c")])
def test_multiline_entries_determine_the_key_height(tmp_path, labels):
    extra = f' + scale_fill_discrete(labels = c({json.dumps(labels[0])}, "{labels[1]}"))'
    opened, _ = _round_trip(_script(tmp_path, extra), [_paint()])
    assert [e["label"] for e in _entries(opened)] == list(labels)


def test_zero_sized_keys_leave_the_script_alone(tmp_path):
    # A nonzero stroke imposes its own positive minimum, even at key.size=0.
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=1:2,y=c(2,5),g=c("A","B"))
p <- ggplot(d,aes(factor(x),y,fill=g)) + geom_col(linewidth=0) +
     theme(legend.key.size=unit(0,"pt"))
""",
    )
    original = source.read_bytes()
    target = tmp_path / "d.json"
    result = chartdoc.open_source(source, target)
    assert not result["ok"] and result["code"] == "r_legend_key_size"
    assert source.read_bytes() == original and not target.exists()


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


@pytest.mark.parametrize(
    "extra",
    [
        ' + theme(legend.position = "top")',
        ' + theme(legend.position = "bottom")',
        ' + theme(legend.position = "left", legend.justification.left = "top")',
        ' + theme(legend.position = "inside", legend.position.inside = c(.4, .68), '
        "legend.justification.inside = c(.25, .8))",
        ' + theme(legend.key.size = unit(3, "cm"))',
        " + guides(fill = guide_legend(ncol = 2))",
        " + theme(legend.title = element_text(hjust = 0.5))",
        ' + theme(legend.title.position = "bottom")',
    ],
    ids=["top", "bottom", "left", "inside", "three-cm", "two-columns", "center", "below"],
)
def test_legend_moves_with_title_bands_and_keeps_its_swatch(tmp_path, extra):
    source = _script(tmp_path, ' + labs(title="Experiment")' + extra)
    opened, _ = _round_trip(source, [_title(0, "text", "Experiment\nRun 2"), _paint()])
    legends = opened["chart"]["binding"]["legend"]
    assert len(legends) == 1 and "grid_layout" in legends[0]
    assert [e["label"] for e in _entries(opened)] == ["ctrl", "treat"]


@pytest.mark.parametrize("by_row", ["TRUE", "FALSE"])
def test_wrapped_keys_keep_their_order_and_spacing(tmp_path, by_row):
    source = _plot(
        tmp_path,
        f"""
d <- data.frame(x=1:5,y=c(1,4,-3,6,2),g=LETTERS[1:5])
p <- ggplot(d,aes(x,y,colour=g)) + geom_point(size=3) +
     guides(colour=guide_legend(nrow=2,byrow={by_row},reverse=TRUE)) +
     theme(legend.position="bottom",legend.text.position="top",legend.title.position="right",
           legend.key.spacing.x=unit(.37,"cm"),legend.key.spacing.y=unit(.14,"cm"))
""",
    )
    opened, _ = _round_trip(source, [_edit(1, "color", "#256579")])
    assert [(e["series"], e["label"]) for e in _entries(opened)] == [
        (f"g{i}", label) for i, label in zip(range(5, 0, -1), "EDCBA", strict=True)
    ]
    grid = opened["chart"]["binding"]["legend"][0]["grid_layout"]
    assert len(grid["widths"]) == 3 and len(grid["heights"]) == 2
    assert grid["by_row"] is (by_row == "TRUE")


def test_fractional_row_gaps_do_not_accumulate_roundoff(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=1:12,y=rep(c(2,-1,3),4),g=sprintf("item-%02d",1:12))
p <- ggplot(d,aes(x,y,colour=g)) + geom_point() +
     theme(legend.text=element_text(size=11), legend.key.height=unit(.52,"cm"),
           legend.key.spacing.y=unit(1.16,"pt"))
""",
    )
    _round_trip(source, [_edit(11, "color", "#0A6468")])

    def last(name):
        svg = (tmp_path / name).read_text("utf-8")
        words = landmarks(svg, float("inf"), set())["texts"]
        return next(item["y"] for item in words if item["text"] == "item-12")

    assert abs(last("redrawn.svg") - last("b.svg")) <= 0.5


@pytest.mark.parametrize(
    "extra, labels",
    [
        ('guide="none"', []),
        ('breaks=c("C", "A")', ["C", "A"]),
        ('breaks=c(NA, "A")', ["NA", "A"]),
    ],
)
def test_missing_colour_level_is_independently_editable(tmp_path, extra, labels):
    source = _plot(
        tmp_path,
        f"""
d <- data.frame(x=c(1,2,1,2,1),y=c(-2,3,4,1,2),g=c("A","A",NA,NA,"C"))
p <- ggplot(d,aes(x,y,colour=g)) + geom_point() +
     scale_colour_discrete(na.value="#996633", {extra})
""",
    )
    opened, _ = _round_trip(
        source,
        [_edit(2, "color", "#116677")],
        """points <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(identical(which(points$colour == "#116677"), 3:4))""",
    )
    assert [row["label"] for row in _entries(opened)] == labels


@pytest.mark.parametrize(
    "extra",
    [
        'theme(legend.position="bottom")',
        'theme(legend.position="right") + scale_colour_discrete(breaks="B")',
        'guides(colour=guide_legend(position="left"),shape=guide_legend(position="top"))',
    ],
    ids=["horizontal", "omit-a", "separate-sides"],
)
def test_colour_and_shape_have_independent_membership_and_samples(tmp_path, extra):
    source = _plot(
        tmp_path,
        f"""
d <- data.frame(x=rep(1:2,4),y=c(3,4,-2,5,4,3,1,5),
                g=rep(c("A","B"),each=4),h=rep(rep(c("I","II"),each=2),2))
p <- ggplot(d,aes(x,y,colour=g,shape=h)) + geom_point(size=3) + {extra}
""",
    )
    opened, records = _round_trip(
        source,
        [_edit(0, "color", "#35687A"), _edit(1, "marker", "s")],
        """pts <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(identical(which(pts$colour == "#35687A"), 1:4),
          identical(which(pts$shape == 15), c(3L,4L,7L,8L)))""",
    )
    assert all(row["writable"] and len(row["locators"]) == 1 for row in records)
    assert len(opened["chart"]["binding"]["legend"]) == 2
    legend = {e["label"]: e["sample_style"] for e in _entries(opened)}
    assert ("A" in legend) == ("breaks" not in extra)
    assert legend["B"]["marker"] == "o" and "color" not in legend["B"]
    assert legend["II"]["color"] == "#000000" and "marker" not in legend["II"]


def _intervals(folder, geom, more=""):
    return _plot(
        folder,
        f"""
d <- data.frame(x=rep(c("Day 1","Day 2","Day 3"),each=2),y=c(2,3,-1,4,5,6),
                g=rep(c("C","S"),3))
p <- ggplot(d,aes(x,y,fill=g)) + geom_col(position="dodge") +
     {geom}(aes(colour=g,ymin=y-.4,ymax=y+.3),position=position_dodge(width=.9)){more}
""",
    )


@pytest.mark.parametrize("geom", ["geom_errorbar", "geom_linerange", "geom_pointrange"])
def test_bar_and_interval_share_a_key_but_keep_separate_edits(tmp_path, geom):
    source = _intervals(tmp_path, geom)
    point = geom == "geom_pointrange"
    opened, records = _round_trip(
        source,
        [_paint(), _edit(0, "color", "#336688"), _edit(2 if point else 1, "color", "#336688")],
        """layers <- ggplot_build(printed[[1]])$data
stopifnot(identical(which(layers[[1]]$fill == "#34785B"), c(1L,3L,5L)),
          all(layers[[2]]$colour == "#336688"))""",
    )
    assert all(row["writable"] for row in records)
    first, second = _entries(opened)
    assert first["series"] == "g1" and second["series"] == "g2"
    assert first["overlay"] == (["l2_g1", "l2_g2"] if point else ["l2_g1"])
    assert second["overlay"] == (["l2_g3", "l2_g4"] if point else ["l2_g2"])


def test_interval_and_fill_can_belong_to_different_guides(tmp_path):
    source = _intervals(tmp_path, "geom_errorbar", ' + scale_colour_discrete(name="Stroke")')
    opened, _ = _round_trip(source, [_edit(1, "color", "#336688")])
    assert len(opened["chart"]["binding"]["legend"]) == 2
    assert all("overlay" not in entry for entry in _entries(opened))


def test_an_unrepresentable_crossbar_key_leaves_nothing(tmp_path):
    source = _intervals(tmp_path, "geom_crossbar")
    original = source.read_bytes()
    target = tmp_path / "d.json"
    result = chartdoc.open_source(source, target)
    assert not result["ok"] and result["code"] == "r_legend_unrecognised"
    assert source.read_bytes() == original and not target.exists()


def test_a_broken_interval_copy_is_never_written(tmp_path, monkeypatch):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=rep(c("day","night"),each=2),y=c(2,2,4,4),g=rep(c("A","B"),2))
p <- ggplot(d,aes(x,y,fill=g)) + geom_col(position="dodge") +
     geom_errorbar(data=d, aes(colour=g,ymin=y-1,ymax=y+1),width=.3) +
     scale_colour_manual(values=c("red","blue"))
""",
    )
    original = source.read_bytes()
    doc = tmp_path / "a.json"
    assert chartdoc.open_source(source, doc)["ok"]
    edited = chartdoc.edit(doc, [_paint()], doc)
    assert chartdoc.copy_status(edited["copy"]["seq"], wait=120)["state"] == "ok"
    check = chartdoc._check_copy

    def spoil(document, adapter, copied, home):
        text = copied.read_text("utf-8")
        assert old in text
        copied.write_text(text.replace(old, new, 1), encoding="utf-8")
        return check(document, adapter, copied, home)

    monkeypatch.setattr(chartdoc, "_check_copy", spoil)
    for old, new in [
        ('values=c("red","blue")', 'values=c("blue","red")'),
        ("data=d,", "data=d[-2,],"),
        ("width=.3", "width=.5"),
        ("data=d,", "data=d[c(2,1,4,3),],"),
    ]:
        target = tmp_path / "bad.R"
        result = chartdoc.write_copy(doc, target)
        assert not result["ok"] and result["code"] in {"r_copy_differs", "r_copy_not_reopenable"}, (
            new
        )
        assert not target.exists() and source.read_bytes() == original
