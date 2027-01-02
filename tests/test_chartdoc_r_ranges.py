"""R interval layers keep their endpoints, line caps, order and independent pens."""

import pytest

from tavotto import chartdoc
from tavotto.engine import chartmodel
from tavotto.rendercore.svgcheck import parse_svg, strip_matplotlib_doctype
from tests.test_chartdoc_r import _ok, _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_bars import _GROUP, _paint, _plot
from tests.test_chartdoc_r_multilayer import _round_trip

_LINE = "axes_0.lines_0"
_POINT = "axes_0.lines_1"
_BOX = "axes_0.barseries_1"
_DATA = 'arm=c("p","q","r"),v=c(4,-2,3)'
_PLOT = "aes(arm,v)) + geom_col() + "
_ENDS = "aes(ymin=v-.35,ymax=v+.42)"


@pytest.mark.parametrize(
    "geom,segments",
    [
        (f'geom_linerange({_ENDS},lineend="square",alpha=.6)', 3),
        (f"geom_errorbar({_ENDS},width=.21)", 9),
        (f"geom_errorbar({_ENDS},width=.15) + coord_flip()", 9),
    ],
    ids=["linerange", "errorbar", "flipped"],
)
def test_intervals_and_their_caps_stay_separate_when_repainted(tmp_path, geom, segments):
    source = _plot(tmp_path, _DATA, _PLOT + geom)
    opened, records = _round_trip(
        source,
        [dict(object=_LINE, prop="color", value="#AD2874")],
        'stopifnot(all(ggplot_build(printed[[1]])$data[[2]]$colour=="#AD2874"))',
    )
    assert records[0]["layer"] == 2
    model = opened["chart"]["model"]
    bar, line = model["series"]
    assert bar["kind"] == "bar" and line["kind"] == "line"
    assert line["interval"]["center"].startswith("position_")
    columns = model["dataset"]["columns"]
    observed = {key: columns[name] for key, name in line["interval"].items()}
    assert observed["center"] == [1, 2, 3]
    assert observed["low"] == pytest.approx([3.65, -2.35, 2.65])
    assert observed["high"] == pytest.approx([4.42, -1.58, 3.42])
    assert ("cap" in observed) == (segments == 9)
    if "cap" in observed:
        assert observed["cap"] == pytest.approx([0.15 if "coord_flip" in geom else 0.21] * 3)
    assert all(model["column_metadata"][name]["result"] for name in line["interval"].values())
    assert len(chartmodel.series_coordinates(line, columns)[0]) == 3 * segments - 1


def test_repainted_translucent_caps_stay_separate_even_at_equal_bounds(tmp_path):
    source = _plot(
        tmp_path,
        _DATA,
        _PLOT + 'geom_errorbar(aes(ymin=v-.35,ymax=ifelse(arm=="p",v-.35,v+.42)),'
        "width=.35,linewidth=1.6,alpha=.5)",
    )
    opened, _ = _round_trip(source, [dict(object=_LINE, prop="color", value="#003366")])
    interval = opened["chart"]["model"]["series"][1]
    assert interval["style"]["alpha"] == pytest.approx(128 / 255)
    for path in (tmp_path / "b.svg", tmp_path / "c.svg"):
        root = parse_svg(strip_matplotlib_doctype(path.read_bytes()))
        strokes = [p for p in root.findall(".//{*}path") if "stroke: #003366" in p.get("style", "")]
        assert len(strokes) == 9 and strokes[0].get("d") == strokes[2].get("d")


def test_dodged_errorbars_follow_the_computed_centres(tmp_path):
    source = _plot(
        tmp_path,
        'x=rep(letters[1:2],2),v=c(1,3,2,4),g=rep(c("A","B"),each=2)',
        'aes(x,v,fill=g)) + geom_col(position="dodge") + '
        f"geom_errorbar({_ENDS},position=position_dodge(.9),width=.2)",
    )
    opened, _ = _round_trip(
        source, [_paint(_GROUP + ".bar_0"), dict(object=_LINE, prop="linewidth", value=1.8)]
    )
    model = opened["chart"]["model"]
    first, second, line = model["series"]
    columns = model["dataset"]["columns"]
    assert columns[line["x"]] == pytest.approx(columns[first["x"]] + columns[second["x"]])


def test_interval_dash_changes_keep_ggplot_pen_lengths(tmp_path):
    source = _plot(
        tmp_path, _DATA, _PLOT + f'geom_linerange({_ENDS},linetype="dashed",linewidth=1)'
    )
    _round_trip(
        source,
        [dict(object=_LINE, prop="linestyle", value=":")],
        'stopifnot(all(ggplot_build(printed[[1]])$data[[2]]$linetype=="13"))',
    )


@pytest.mark.parametrize(
    "flip,shape",
    [(False, ""), (True, ""), (False, ',shape=22,fill="white",alpha=.55')],
    ids=["vertical", "flipped", "translucent-square"],
)
def test_pointrange_colour_is_shared_but_size_and_linewidth_are_independent(tmp_path, flip, shape):
    source = _plot(
        tmp_path,
        _DATA,
        _PLOT
        + f'geom_pointrange({_ENDS},size=.68,linewidth=.62,colour="navy"{shape})'
        + (" + coord_flip()" if flip else ""),
    )
    selected = _POINT if flip else _LINE
    pen = (
        dict(object=_LINE, prop="linewidth", value=1.35)
        if flip
        else dict(object=_POINT, prop="markersize", value=7.5)
    )
    check = (
        "all(abs(d$linewidth * .75 * ggplot2::.pt - 1.35) < .0001), all(d$size == .68)"
        if flip
        else "all(abs((d$size * 4 * ggplot2::.pt + d$stroke * ggplot2::.stroke / 2) * .75 - 7.5) < .0001), all(d$linewidth == .62)"
    )
    opened, records = _round_trip(
        source,
        [dict(object=selected, prop="color", value="#2A7368"), pen],
        'd <- ggplot_build(printed[[1]])$data[[2]]\nstopifnot(all(d$colour=="#2A7368"),'
        + check
        + ")",
    )
    model = opened["chart"]["model"]
    _, interval, point = model["series"]
    assert point["kind"] == "scatter" and point["style_sources"] == {"color": interval["id"]}
    assert point["y" if flip else "x"] == interval["interval"]["center"]
    assert model["dataset"]["columns"][point["x" if flip else "y"]] == [4, -2, 3]
    colour = next(r for r in records if r["prop"] == "color")
    assert colour["layer"] == 2 and colour["affected"] == [_LINE, _POINT]


@pytest.mark.parametrize("clip", ["on", "off"])
def test_enlarged_point_estimate_at_the_panel_edge_follows_its_clip(tmp_path, clip):
    source = _plot(
        tmp_path,
        "arm=letters[1:3],v=c(2,8,-3),s=c(.4,.03,.35)",
        _PLOT
        + 'geom_pointrange(aes(ymin=v-s,ymax=v+s),size=1,colour="#452650") + '
        + "scale_y_continuous(expand=expansion(mult=c(.05,0)),breaks=c(-3,0,3,6)) + "
        + f'coord_cartesian(clip="{clip}") + labs(title="Estimates") + theme_minimal()',
    )
    opened, records = _round_trip(
        source,
        [dict(object=_POINT, prop="markersize", value=14.5)],
        f'''p <- printed[[1]]
d <- ggplot_build(p)$data[[2]]
diameter <- (d$size * 4 * ggplot2::.pt + d$stroke * ggplot2::.stroke / 2) * .75
stopifnot(p$coordinates$clip == "{clip}", all(abs(diameter - 14.5) < .0001))''',
    )
    model = opened["chart"]["model"]
    assert model["axes"][0].get("clip_data", False) == (clip == "on")
    assert model["series"][2]["style"]["markersize"] < records[0]["after"] == 14.5


def test_horizontal_pointrange_keeps_only_the_drawn_estimates_and_intervals(tmp_path):
    source = _plot(
        tmp_path,
        _DATA,
        'aes(v,arm)) + geom_col(orientation="y") + '
        "geom_pointrange(aes(x=c(4,NA_real_,3),xmin=v-.25,xmax=v+.5),"
        'orientation="y",shape=21,fill="white",colour="navy",na.rm=TRUE)',
    )
    opened, _ = _round_trip(
        source,
        [dict(object=_LINE, prop="color", value="#83524B")],
        """d <- ggplot_build(printed[[1]])$data[[2]]
stopifnot(is.na(d$x[2]), all(d$colour == "#83524B"), all(d$fill == "white"))""",
    )
    model = opened["chart"]["model"]
    _, line, point = model["series"]
    assert line["orientation"] == "horizontal"
    columns = model["dataset"]["columns"]
    assert columns[line["interval"]["low"]] == [3.75, 2.75]
    assert columns[point["x"]] == [4, 3] and columns[point["y"]] == [1, 3]


def test_pointrange_colour_does_not_leak_to_a_same_colour_point_overlay(tmp_path):
    source = _plot(
        tmp_path,
        _DATA,
        _PLOT
        + f'geom_pointrange({_ENDS},colour="#274367") + '
        + 'geom_point(aes(y=v/2),colour="#274367",size=2)',
    )
    opened, records = _round_trip(
        source,
        [dict(object=_POINT, prop="color", value="#B54E63")],
        """d <- ggplot_build(printed[[1]])$data
stopifnot(all(d[[2]]$colour == "#B54E63"), all(d[[3]]$colour == "#274367"))""",
    )
    _, line, point, overlay = opened["chart"]["model"]["series"]
    assert point["style_sources"] == {"color": line["id"]}
    assert "color" not in overlay.get("style_sources", {})
    (record,) = records
    assert record["layer"] == 2 and record["affected"] == [_LINE, _POINT]


def test_point_overlay_above_a_bar_and_interval_writes_only_its_layer(tmp_path):
    source = _plot(
        tmp_path,
        _DATA,
        _PLOT + f"geom_errorbar({_ENDS},width=.17) + geom_point(aes(y=v-.25),size=2.7)",
    )
    opened, records = _round_trip(
        source,
        [_paint(_GROUP + ".bar_2"), dict(object=_POINT, prop="color", value="#A83843")],
        """d <- ggplot_build(printed[[1]])$data
stopifnot(all(d[[2]]$colour == "black"), all(d[[3]]$colour == "#A83843"))""",
    )
    assert [s["kind"] for s in opened["chart"]["model"]["series"]] == ["bar", "line", "scatter"]
    assert {r["layer"] for r in records} == {1, 3}


def test_flipped_overlay_uses_the_point_layers_own_rows(tmp_path):
    source = _plot(
        tmp_path,
        _DATA,
        _PLOT + 'geom_point(data=data.frame(arm=c("p","r","p","q"),v=c(2.1,1.8,2.9,NA)),'
        'na.rm=TRUE,colour="navy",size=2.3) + coord_flip()',
    )
    opened, records = _round_trip(source, [dict(object=_LINE, prop="color", value="#239654")])
    model = opened["chart"]["model"]
    _, point = model["series"]
    assert model["dataset"]["columns"][point["x"]] == [2.1, 1.8, 2.9]
    assert model["dataset"]["columns"][point["y"]] == [1, 3, 1]
    assert records[0]["geometry"] == "points" and records[0]["layer"] == 2


def test_coordinate_flip_also_keeps_the_points_without_a_bar_layer(tmp_path):
    source = _plot(
        tmp_path,
        _DATA,
        'aes(arm,v)) + geom_point(size=2.4) + scale_x_discrete(breaks=c("r","p")) + '
        "scale_y_reverse() + coord_flip()",
    )
    opened, records = _round_trip(
        source,
        [dict(object=_LINE, prop="color", value="#239654")],
        """points <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(all(points$colour == "#239654"), all(points$x == 1:3), all(points$y == c(-4,2,-3)))""",
    )
    model = opened["chart"]["model"]
    (point,) = model["series"]
    assert model["dataset"]["columns"][point["x"]] == [4, -2, 3]
    assert model["dataset"]["columns"][point["y"]] == [1, 2, 3]
    ticks = model["axes"][0]["named_ticks"]["y"]
    assert [(tick["value"], tick["label"]) for tick in ticks] == [(1, "p"), (3, "r")]
    assert records[0]["layer"] == 1


def test_crossbar_box_and_middle_pen_are_independent(tmp_path):
    source = _plot(
        tmp_path,
        _DATA,
        _PLOT + f'geom_crossbar({_ENDS},width=.35,fill="white",middle.linewidth=1.4)',
    )
    opened, records = _round_trip(
        source,
        [
            dict(object=_BOX, prop="edgecolor", value="#4183A1"),
            dict(object=_LINE, prop="color", value="#B0348F"),
        ],
        """gp <- ggplot_build(printed[[1]])$plot$layers[[2]]$computed_geom_params
stopifnot(gp$box_gp$colour=="#4183A1", gp$middle_gp$colour=="#B0348F")""",
    )
    assert [s["kind"] for s in opened["chart"]["model"]["series"]] == ["bar", "bar", "line"]
    middle = opened["chart"]["model"]["series"][-1]
    assert middle["orientation"] == "horizontal" and "cap" not in middle["interval"]
    box = opened["chart"]["model"]["series"][1]
    columns = opened["chart"]["model"]["dataset"]["columns"]
    assert columns[box["width_column"]] == pytest.approx([0.35] * 3)
    assert columns[middle["interval"]["center"]] == [4, -2, 3]
    assert [r["layer"] for r in records] == [2, 2]


@pytest.mark.parametrize(
    "geom,part",
    [
        (f"geom_linerange({_ENDS},linewidth=c(1,.4,.6))", "linewidth"),
        pytest.param(
            f'geom_errorbar({_ENDS},colour=c("red","navy","red"))',
            "colour",
            id="varied_colour",
        ),
        pytest.param(
            f'geom_linerange({_ENDS},linetype=c("solid","dashed","solid"))',
            "linetype",
            id="varied_linetype",
        ),
        pytest.param(
            f'geom_crossbar({_ENDS},fill=c("white","gold","white"))',
            "fill",
            id="varied_fill",
        ),
        pytest.param(
            f"geom_pointrange({_ENDS},alpha=c(.35,.85,.35))",
            "alpha",
            id="varied_alpha",
        ),
        (f"geom_crossbar({_ENDS},width=0)", "width"),
        ("geom_linerange(aes(ymin=v+1,ymax=v-1))", "bounds"),
        (f"geom_pointrange({_ENDS},size=c(.5,.7,.8))", "point"),
    ],
)
def test_interval_style_refusal_preserves_the_source(tmp_path, geom, part):
    folder = tmp_path / "original"
    folder.mkdir()
    source = _plot(folder, _DATA, _PLOT + geom)
    original = source.read_bytes()
    result = chartdoc.open_source(source, folder / "document.json")
    assert not result["ok"] and result["code"] == "r_interval_style"
    assert result["params"] == {"part": part}
    assert source.read_bytes() == original and list(folder.iterdir()) == [source]


def test_labels_must_follow_all_interval_layers(tmp_path):
    text = 'geom_text(aes(y=v/2,label=n),size=3,colour="white")'
    interval = f'geom_errorbar({_ENDS},width=.21,lineend="square")'
    data = _DATA + ",n=11:13"
    for name, layers, reason in (
        ("text", "aes(arm,v)) + " + text, "r_geometry_unrecognised"),
        ("interval", "aes(arm,v)) + " + interval, "r_geometry_unrecognised"),
        ("under", _PLOT + text + " + " + interval, "r_layer_count"),
    ):
        before = tmp_path / name
        before.mkdir()
        source = _plot(before, data, layers)
        original = source.read_bytes()
        result = chartdoc.open_source(source, before / "document.json")
        assert not result["ok"] and result["code"] == reason and not result["params"]
        assert source.read_bytes() == original and list(before.iterdir()) == [source]
    # The same geometries in paint order must survive a real edit and redraw.
    reordered = _plot(tmp_path, data, _PLOT + interval + " + " + text)
    _, records = _round_trip(reordered, [dict(object="fig.texts_0", prop="text", value="X")])
    assert records[0]["layer"] == 3


def test_unsupported_interval_edit_is_reported_before_saving(tmp_path):
    source = _plot(tmp_path, _DATA, _PLOT + f"geom_linerange({_ENDS})")
    original = source.read_bytes()
    opened, edited = tmp_path / "a.json", tmp_path / "b.json"
    _ok(chartdoc.open_source(source, opened))
    edits = [_paint(), dict(object=_LINE, prop="visible", value=False)]
    result = _ok(chartdoc.edit(opened, edits, edited))
    bar, record = result["records"]
    assert bar["object"] == _GROUP and bar["writable"]
    assert record["object"] == _LINE
    assert not record["writable"] and record["reason"] == "r_write_interval_style"
    assert chartdoc.copy_status(result["copy"]["seq"], wait=120)["state"] == "refused"
    copy = tmp_path / "bad.R"
    assert not chartdoc.write_copy(edited, copy)["ok"]
    assert not copy.exists() and source.read_bytes() == original

    # Undoing just the unsupported edit leaves the independent bar edit ready to save.
    ready = tmp_path / "ready.json"
    kept = _ok(chartdoc.reset(edited, _LINE, ready))
    assert chartdoc.copy_status(kept["copy"]["seq"], wait=120)["state"] == "ok"
    saved = _ok(chartdoc.write_copy(ready, tmp_path / "kept.R"))
    (record,) = saved["records"]
    assert record["object"] == _GROUP and record["after"].upper() == "#34785B"
    assert source.read_bytes() == original


@pytest.mark.parametrize("position", ["position_jitter(width=.1)", "position_jitterdodge()"])
def test_random_interval_positions_fail_without_leaving_files(tmp_path, position):
    folder = tmp_path / "random"
    folder.mkdir()
    source = _plot(
        folder,
        'arm=rep(letters[1:3],each=2),v=c(1,2,2,3,4,3),g=rep(c("a","b"),3)',
        'aes(arm,v,fill=g)) + geom_col(position="dodge") + '
        f"geom_errorbar({_ENDS},width=.2,position={position})",
    )
    original = source.read_bytes()
    result = chartdoc.open_source(source, folder / "document.json")
    assert not result["ok"] and result["code"] == "r_geometry_unrecognised"
    assert not result["params"] and source.read_bytes() == original
    assert list(folder.iterdir()) == [source]


@pytest.mark.parametrize(
    "shape,fill,target",
    [(21, "#274367", _POINT), (22, "#C68F54", _LINE), (22, "#25788566", _POINT)],
    ids=["same-colour", "independent-fills", "translucent-square"],
)
def test_pointrange_fill_is_independent_without_a_marker_outline(tmp_path, shape, fill, target):
    ink, change = "#274367", "#BA476A"
    alpha = ".5" if len(fill) == 7 else "NA_real_"
    source = _plot(
        tmp_path,
        _DATA,
        _PLOT + f'geom_pointrange({_ENDS},shape={shape},colour="{ink}",fill="{fill}",'
        f"stroke=0,size=.82,alpha={alpha})",
    )
    opened, records = _round_trip(
        source,
        [dict(object=target, prop="color", value=change)],
        f'''p <- ggplot_build(printed[[1]])$data[[2]]
stopifnot(all(p$colour == "{change if target == _LINE else ink}"),
          all(p$fill == "{change + fill[7:] if target == _POINT else fill}"), all(p$stroke == 0))''',
    )
    _, line, marker = opened["chart"]["model"]["series"]
    assert "color" not in marker.get("style_sources", {})
    assert line["style"]["color"] == ink and marker["style"]["color"] == fill[:7]
    (record,) = records
    assert record["affected"] == [target]


def test_invisible_marker_fill_cannot_make_a_hidden_point_appear_on_save(tmp_path):
    source = _plot(
        tmp_path,
        _DATA,
        _PLOT + f'geom_pointrange({_ENDS},shape=21,colour="navy",fill=NA,stroke=0,alpha=.5)',
    )
    original = source.read_bytes()
    opened, edited = tmp_path / "a.json", tmp_path / "b.json"
    _ok(chartdoc.open_source(source, opened))
    kept = dict(object=_LINE, prop="color", value="#2B784B")
    hidden = dict(object=_POINT, prop="color", value="#AA4673")
    result = _ok(chartdoc.edit(opened, [kept, hidden], edited))
    line, marker = result["records"]
    assert line["writable"] and line["affected"] == [_LINE]
    assert not marker["writable"] and marker["reason"] == "r_write_interval_style"
    assert chartdoc.copy_status(result["copy"]["seq"], wait=120)["state"] == "refused"
    copy = tmp_path / "bad.R"
    assert not chartdoc.write_copy(edited, copy)["ok"]
    assert not copy.exists() and source.read_bytes() == original


@pytest.mark.parametrize(
    "bars,points,coord",
    [("", "", ""), ("alpha=.5,", "shape=21,size=2.5,", " + coord_flip()")],
    ids=["default-dot", "translucent-flip"],
)
def test_a_dodged_point_over_a_bar_uses_the_same_key_cell(tmp_path, bars, points, coord):
    source = _plot(
        tmp_path,
        'x=rep(letters[1:3],2),y=c(3,-2,6,1,4,-3),g=rep(c("a","b"),each=3)',
        f'aes(x,y,fill=g)) + geom_col({bars}position="dodge") + '
        f"geom_point({points}position=position_dodge(.9)){coord}",
    )
    opened, records = _round_trip(
        source,
        [
            _paint(),
            _paint(_GROUP + ".bar_0", "#BA5633"),
            dict(object=_LINE, prop="color", value="#7B2890"),
        ],
        """d <- ggplot_build(printed[[1]])$data
stopifnot(identical(d[[1]]$fill[1:3], c("#BA5633","#34785B","#34785B")),
          all(d[[2]]$colour[1:3] == "#7B2890"), all(d[[2]]$colour[4:6] != "#7B2890"))""",
    )
    keys = opened["chart"]["binding"]["legend"][0]["entries"]
    assert [(k["series"], k["sample"], k["overlay"]) for k in keys] == [
        ("g1", "series_style", ["l2_g1"]),
        ("g2", "series_style", ["l2_g2"]),
    ]
    assert [r["layer"] for r in records] == [1, 1, 2]


def test_interleaved_bar_and_point_groups_share_keys_but_keep_separate_row_orders(tmp_path):
    source = _plot(
        tmp_path,
        'x=c("Q","Q","R","R"),y=c(3,5,4,6),g=c("B","A","A","B")',
        'aes(x,y,fill=g)) + geom_col(colour="#133653",linewidth=.6) + '
        'geom_point(aes(y=2),shape=21,size=3.5,colour="#022230")',
    )
    opened, records = _round_trip(
        source,
        [_paint(_BOX + ".bar_0"), dict(object=_LINE, prop="color", value="#7B2890")],
        """d <- ggplot_build(printed[[1]])$data
stopifnot(identical(which(d[[1]]$fill=="#34785B"),1L),
          identical(which(d[[2]]$colour=="#7B2890"), c(2L,3L)),
          d[[2]]$fill[1] == d[[2]]$fill[4], d[[2]]$fill[1] != "#34785B")""",
    )
    series = opened["chart"]["model"]["series"]
    assert [s["row_order"] for s in series] == [
        dict(group=head, rows=rows) for head in ("g1", "l2_g1") for rows in ([1, 2], [0, 3])
    ]
    keys = opened["chart"]["binding"]["legend"][0]["entries"]
    assert [(k["series"], k["overlay"]) for k in keys] == [("g1", ["l2_g1"]), ("g2", ["l2_g2"])]
    assert [r["layer"] for r in records] == [1, 2]
