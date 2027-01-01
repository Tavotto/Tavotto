"""A legend edit is useful as a preview only when its write status is truthful."""

import json

import pytest

from tavotto import chartdoc, chartdoc_r
from tavotto.rchart import legend
from tests.test_chartdoc_r import (
    _ok,
    _previewed,
    _redrawn,
    _renderer as _renderer,
    _script,
    _title,
    pytestmark as pytestmark,
)
from tests.test_chartdoc_r_bars import _paint
from tests.test_chartdoc_r_lines import _edit, _plot
from tests.test_chartdoc_r_multilayer import _round_trip

_LEG = "axes_0.legend"


def _style(prop, value, gid=_LEG):
    return dict(object=gid, prop=prop, value=value)


def _preview(source, edits, reference=None):
    folder = source.parent
    before = source.read_bytes()
    old, new, output = (folder / f for f in ("a.json", "b.json", "copy.R"))
    _ok(chartdoc.open_source(source, old))
    original = _previewed(folder, old)
    result = _ok(chartdoc.edit(old, edits, new))
    assert len(result["records"]) == len(edits)
    assert not any(r["writable"] for r in result["records"])
    assert [r["reason"] for r in result["records"]] == [
        "r_label_write_unsupported"
        if e["prop"] in {"text", "title"}
        else "r_legend_write_unsupported"
        for e in edits
    ]
    check = chartdoc.copy_status(result["copy"]["seq"], wait=120)
    assert check["state"] == "refused" and check["code"] == result["records"][0]["reason"]
    preview = _previewed(folder, new)
    assert preview != original
    if reference:
        assert not chartdoc_r._compare(_redrawn(folder, reference), preview)
    saved = chartdoc.write_copy(new, output)
    assert not saved["ok"] and saved["records"][0]["reason"] == check["code"]
    assert not output.exists() and source.read_bytes() == before
    for i, gid in enumerate(dict.fromkeys(e["object"] for e in edits)):
        reset = folder / f"reset-{i}.json"
        undo = _ok(chartdoc.reset(new, gid, reset))
        new = reset
    assert chartdoc.copy_status(undo["copy"]["seq"], wait=120)["state"] == "ok"
    assert _previewed(folder, new) == original


_INSIDE = (
    ' + theme(legend.position="inside",legend.position.inside=c(.7,.45),'
    "legend.justification.inside=c(.5,.5))"
)


@pytest.mark.parametrize(
    "edits,breaks",
    [
        ([_style("entry_order", [1, 0])], 'c("treat","ctrl")'),
        ([_style("visible", False, _LEG + ".texts_0")], '"treat"'),
        ([_style("visible", False, _LEG + ".texts_1")], '"ctrl"'),
    ],
    ids=["reverse", "hide-first", "hide-last"],
)
def test_changing_visible_entries_reflows_only_the_current_cells(tmp_path, edits, breaks):
    extra = _INSIDE + " + guides(fill=guide_legend(ncol=2))"
    reference = _script(tmp_path, extra + f" + scale_fill_discrete(breaks={breaks})", "ref.R")
    _preview(_script(tmp_path, extra), edits, reference)


def test_a_partial_legend_keeps_explicitly_reserved_rows_and_columns(tmp_path):
    extra = _INSIDE + (
        ' + guides(fill=guide_legend(nrow=2,ncol=3)) + scale_fill_discrete(breaks="ctrl")'
    )
    opened, _ = _round_trip(_script(tmp_path, extra), [_paint()])
    guide = opened["chart"]["binding"]["legend"][0]
    assert len(guide["entries"]) == 1
    assert len(guide["grid_layout"]["widths"]) == 3
    assert len(guide["grid_layout"]["heights"]) == 2


@pytest.mark.parametrize(
    "edit",
    [_style("fontsize", 17.6), _style("text", "a longer control label", _LEG + ".texts_0")],
    ids=["double-font", "long-label"],
)
def test_editing_the_right_legend_cannot_write_an_unreflowed_panel(tmp_path, edit):
    _preview(_script(tmp_path), [edit])


def test_editing_the_title_artist_reads_back_the_new_title_and_size(tmp_path):
    extra = _INSIDE + ' + theme(legend.title=element_text(face="bold"))'
    source = _script(tmp_path, extra)
    reference = _script(
        tmp_path,
        extra + ' + labs(fill="Dose") + theme(legend.title=element_text(size=14))',
        "ref.R",
    )
    heading = _LEG + ".title"
    _preview(source, [_style("text", "Dose", heading), _style("fontsize", 14, heading)], reference)


def test_the_legend_and_its_entry_do_not_change_the_bar_write_record(tmp_path):
    source = _script(tmp_path)
    before = source.read_bytes()
    old, new = tmp_path / "a.json", tmp_path / "b.json"
    _ok(chartdoc.open_source(source, old))
    changed = [
        _style("title", "Dose"),
        _style("loc", "center"),
        _style("color", "#2A4762", _LEG + ".texts_0"),
        _paint(),
    ]
    result = _ok(chartdoc.edit(old, changed, new))
    assert [(r["object"], r["prop"]) for r in result["records"]] == [
        (e["object"], e["prop"]) for e in changed
    ]
    assert [r["reason"] for r in result["records"][:-1]] == [
        "r_label_write_unsupported",
        "r_legend_write_unsupported",
        "r_legend_write_unsupported",
    ]
    assert [r["writable"] for r in result["records"]] == [False, False, False, True]
    assert source.read_bytes() == before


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


def test_hidden_second_guide_does_not_reserve_a_gap(tmp_path):
    data = """
d <- data.frame(x=rep(1:2,2),y=c(2,1,3,5),g=rep(c("a","b"),each=2),h=rep(c("i","ii"),2))
p <- ggplot(d,aes(x,y,colour=g,shape=h)) + geom_point(size=2.6) +
     guides(colour=guide_legend(order=1), shape=guide_legend(order=2))
"""
    source = _plot(tmp_path, data.rstrip() + _INSIDE + "\n")
    reference = tmp_path / "reference.R"
    reference.write_text(
        source.read_text(encoding="utf-8").replace("print(p)", 'print(p + guides(shape="none"))'),
        encoding="utf-8",
    )
    _preview(source, [_style("visible", False, "fig.legend_0")], reference)


@pytest.mark.parametrize(
    "extra",
    [
        ' + theme(legend.background = element_rect(fill = "#FFEEAA"))',
        ' + theme(legend.background = element_rect(fill = "grey95", colour = "black"))',
        ' + theme(legend.background = element_rect(fill = NA, colour = "#447A88", linewidth=.8))',
    ],
    ids=["fill", "fill-and-outline", "outline"],
)
def test_frame_and_title_follow_their_own_theme_elements(tmp_path, extra):
    _round_trip(_script(tmp_path, extra), [_paint()])


@pytest.mark.parametrize(
    "style,face,text",
    [
        ('legend.text = element_text(face = "italic")', "italic", "ctrl"),
        (
            'legend.position = "bottom", legend.title = element_text(face = "bold.italic")',
            "bolditalic",
            "group",
        ),
        (
            'legend.title = element_text(colour="#884722",face="bold"),'
            'legend.text=element_text(colour="#4678B6")',
            "bold",
            "group",
        ),
    ],
    ids=["italic-label", "bold-italic-title", "bold-coloured-title"],
)
def test_legend_faces_survive_both_paint_and_text_edits(tmp_path, style, face, text):
    source = _script(
        tmp_path, f' + coord_cartesian(clip="on") + labs(title="Trial") + theme({style})'
    )
    _round_trip(source, [_paint(), _title(0, "text", "Trial\nRun two")])
    for name in ("a.json", "b.json", "c.json"):
        drawing = _previewed(tmp_path, tmp_path / name)
        assert [m["face"] for m in drawing if m.get("text") == text] == [face]


def test_the_legend_heading_and_plot_title_can_both_be_bold(tmp_path):
    source = _script(
        tmp_path,
        ' + labs(title="Study") + theme(legend.position="bottom",'
        'legend.title=element_text(face="bold"),plot.title=element_text(face="bold"))',
    )
    before = source.read_bytes()
    output = tmp_path / "opened.json"
    _ok(chartdoc.open_source(source, output))
    ink = _previewed(tmp_path, output)
    assert [m["face"] for m in ink if m.get("text") in ("Study", "group")] == ["bold", "bold"]
    assert source.read_bytes() == before


def test_a_dashed_frame_has_a_specific_refusal(tmp_path):
    source = _script(
        tmp_path, ' + theme(legend.background=element_rect(colour="black",linetype=2))'
    )
    before = source.read_bytes()
    out = tmp_path / "fail.json"
    result = chartdoc.open_source(source, out)
    assert not result["ok"] and result["code"] == "r_dashed_line"
    assert not out.exists() and source.read_bytes() == before


def test_repainted_bars_keep_independent_group_identities_even_when_inks_match(tmp_path):
    source = _script(tmp_path)
    _, records = _round_trip(
        source,
        [_style("facecolor", "#00BFC4", "axes_0.barseries_0")],
        'stopifnot(all(ggplot_build(printed[[1]])$data[[1]]$fill=="#00BFC4"))',
    )
    assert records[0]["writable"]
    # A swap of equal swatches is invisible in the pixels. It must still
    # fail the per-group position check, independently of the paint check.
    _, (keys,) = legend.split((tmp_path / "b.svg").read_text("utf-8"), [{}])
    names = [("g1", "#00BFC4"), ("g2", "#00BFC4")]
    boxes = legend._swatches(keys, names, 0)["keys"]
    assert len(boxes) == 2
    found = dict(source_keys=[boxes], source_paint=[legend.paint(keys)])
    assert not legend.verify(found, [keys])
    swapped = keys.replace(".sample_0", ".temp").replace(".sample_1", ".sample_0")
    wrong = legend.verify(found, [swapped.replace(".temp", ".sample_1")])
    assert [difference["code"] for difference in wrong] == ["legend_key", "legend_key"]
    copy = tmp_path / "copy.R"
    second = tmp_path / "second"
    second.mkdir()
    again = second / "again.R"
    again.write_bytes(copy.read_bytes())
    _, records = _round_trip(
        again,
        [_paint()],
        'stopifnot(identical(which(ggplot_build(printed[[1]])$data[[1]]$fill=="#34785B"),1:3))',
    )
    assert {x["group"] for x in records[0]["locators"]} == {"ctrl"}
    keys = json.loads((second / "c.json").read_bytes())["chart"]["binding"]["legend"][0]["entries"]
    assert [item["series"] for item in keys] == ["g1", "g2"]


def test_pointrange_inherits_the_group_fill_while_its_line_stays_editable(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=rep(c("A","B","C"),each=2),y=c(2,3,-1,4,5,6),g=rep(c("C","S"),3))
p <- ggplot(d,aes(x,y,fill=g)) + geom_col(position="dodge") +
     geom_pointrange(aes(ymin=y-.4,ymax=y+.3),shape=21,position=position_dodge(width=.9))
""",
    )
    opened, _ = _round_trip(
        source,
        [_paint(), _edit(0, "color", "#336688"), _edit(3, "markersize", 9)],
        """layers <- ggplot_build(printed[[1]])$data
stopifnot(identical(which(layers[[2]]$colour=="#336688"),c(1L,3L,5L)),
   identical(which(layers[[1]]$fill=="#34785B"),c(1L,3L,5L)))""",
    )
    first = opened["chart"]["binding"]["legend"][0]["entries"][0]
    assert first["overlay"] == ["l2_g1", "l2_g2"]


@pytest.mark.parametrize(
    "overrides", ['colour="#884422",size=4', 'colour="#884422",shape=17,size=4']
)
def test_explicit_guide_ink_is_independent_of_source_edits(tmp_path, overrides):
    source = _plot(
        tmp_path,
        f"""
d <- data.frame(u=rep(1:3,2),v=c(3,9,6,2,5,3),g=rep(c("a","b"),each=3))
p <- ggplot(d,aes(u,v,colour=g)) + geom_point(size=2.25)+
     guides(colour=guide_legend(override.aes=list({overrides})))
""",
    )
    opened, records = _round_trip(
        source,
        [_edit(0, "color", "#156A80")],
        'stopifnot(identical(which(ggplot_build(printed[[1]])$data[[1]]$colour=="#156A80"),1:3))',
    )
    assert records[0]["writable"]
    for doc in [opened, json.loads((tmp_path / "c.json").read_bytes())]:
        entries = doc["chart"]["binding"]["legend"][0]["entries"]
        assert all(e["sample_style"]["color"] == "#884422" for e in entries)
        assert all("markersize" in e["sample_style"] for e in entries)
        assert all(("marker" in e["sample_style"]) == ("shape" in overrides) for e in entries)


def test_reversing_a_subset_of_keys_does_not_reverse_overlapping_points(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(time=c(1,2,3,1,2,1,2,3),v=c(2,4,NA,-1,3,2.02,1,3),
      arm=factor(rep(c("Z","M","A"),c(3,2,3)),levels=c("Z","M","A")))
p <- ggplot(d,aes(time,v,colour=arm)) + geom_point(size=4,na.rm=TRUE) +
     scale_colour_discrete(breaks=c("A","Z"))
""",
    )
    opened, _ = _round_trip(
        source,
        [_edit(0, "color", "#354875")],
        'stopifnot(identical(which(ggplot_build(printed[[1]])$data[[1]]$colour=="#354875"),1:3))',
    )
    for doc in [opened, json.loads((tmp_path / "c.json").read_bytes())]:
        entries = doc["chart"]["binding"]["legend"][0]["entries"]
        assert [(e["series"], e["label"]) for e in entries] == [("g3", "A"), ("g1", "Z")]
