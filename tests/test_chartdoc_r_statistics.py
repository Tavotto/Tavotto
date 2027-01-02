"""Statistical layers use ggplot2's own coordinates, including its off-page dash origins."""

import pytest

from tavotto import chartdoc
from tavotto.engine import chartconnections
from tests.test_chartdoc_r import _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_lines import _edit, _plot
from tests.test_chartdoc_r_multilayer import _round_trip

_DATA = "d <- data.frame(x=1:6,y=c(1,4,NA,9,-3,7))\np <- ggplot(d,aes(x,y)) + "


def test_reference_lines_retain_endpoints_and_do_not_repaint_the_points(tmp_path):
    source = _plot(
        tmp_path,
        _DATA
        + """
geom_point(colour="tan") +
geom_hline(yintercept=c(1,2,2),colour="red",linetype="dashed") +
geom_vline(xintercept=4,alpha=.5) +
geom_abline(slope=1,intercept=1,colour="purple",linetype="dashed") +
annotate("text",x=2,y=7,label="Arrow")
""",
    )
    opened, edits = _round_trip(
        source,
        [
            _edit(2, "color", "#135F6A"),
            _edit(3, "linewidth", 2.2),
            _edit(4, "linestyle", ":"),
            dict(object="fig.texts_0", prop="text", value="Slope"),
        ],
        """
d <- ggplot_build(printed[[1]])$data
stopifnot(all(d[[1]]$colour=="tan"), identical(d[[1]]$y,c(1,4,NA,9,-3,7)))
stopifnot(identical(d[[2]]$colour,c("red","#135F6A","#135F6A")), identical(d[[2]]$yintercept,c(1,2,2)))
stopifnot(isTRUE(all.equal(d[[3]]$linewidth*ggplot2::.pt*.75,2.2)),d[[3]]$alpha==.5)
stopifnot(d[[4]]$linetype=="13",d[[5]]$label=="Slope")
""",
    )
    model = opened["chart"]["model"]
    assert [e["layer"] for e in edits] == [2, 3, 4, 5]
    point, *rules = model["series"]
    assert point["kind"] == "scatter"
    assert [line["reference_line"] for line in rules] == [
        {"y": 1},
        {"y": 2},
        {"x": 4},
        {"slope": 1, "intercept": 1},
    ]
    columns = model["dataset"]["columns"]
    assert [columns[line["x"]] for line in rules] == [[1], [2], [4], [1]]
    assert columns[rules[-1]["y"]] == [1]


def test_references_follow_the_current_panel_and_keep_the_oblique_dash_origin():
    for left, right in ((-4, 10), (-15, 20)):
        xlim, ylim = (left, right), (30, -60)
        span = right - left
        ends = chartconnections.reference_segment
        assert ends({"x": 3}, xlim, ylim) == ((3, 3), ylim)
        assert ends({"y": 4}, xlim, ylim) == (xlim, (4, 4))
        assert ends({"slope": -2, "intercept": 3}, xlim, ylim) == (
            (left - span, right + span),
            (3 - 2 * (left - span), 3 - 2 * (right + span)),
        )


def test_log_and_reverse_rules_stay_in_data_coordinates(tmp_path):
    source = _plot(
        tmp_path,
        _DATA
        + """
geom_point() + geom_hline(yintercept=-2) + geom_vline(xintercept=3) +
scale_x_log10() + scale_y_reverse()
""",
    )
    opened, _ = _round_trip(
        source,
        [_edit(1, "linestyle", "--"), _edit(2, "color", "#744321")],
        """
d <- ggplot_build(printed[[1]])$data
stopifnot(d[[2]]$yintercept==2,d[[3]]$xintercept==log10(3))
""",
    )
    axis = opened["chart"]["model"]["axes"][0]
    assert axis["ylim"] == pytest.approx([-3.6, 9.6]) and axis["invert_y"]
    _, h, v = opened["chart"]["model"]["series"]
    assert h["reference_line"] == {"y": -2}
    assert v["reference_line"]["x"] == pytest.approx(3)


def test_segments_and_fixed_annotation_keep_their_rows_and_independent_pens(tmp_path):
    source = _plot(
        tmp_path,
        _DATA
        + """
geom_segment(aes(xend=x+.5,yend=y+.6),alpha=.4) +
annotate("segment",x=1,xend=3,y=8,yend=4,colour="red")
""",
    )
    opened, edits = _round_trip(
        source,
        [_edit(0, "color", "#004B58"), _edit(1, "linewidth", 3.2)],
        """
d <- ggplot_build(printed[[1]])$data
stopifnot(nrow(d[[1]])==6L,is.na(d[[1]]$yend[3]), all(d[[1]]$colour=="#004B58"))
stopifnot(d[[2]]$colour=="red", d[[2]]$xend==3)
""",
    )
    model = opened["chart"]["model"]
    assert [e["layer"] for e in edits] == [1, 2]
    lines, note = model["series"]
    assert model["dataset"]["columns"][lines["x"]] == [
        1,
        1.5,
        "",
        2,
        2.5,
        "",
        4,
        4.5,
        "",
        5,
        5.5,
        "",
        6,
        6.5,
    ]
    assert model["dataset"]["columns"][note["x"]] == [1, 3]


@pytest.mark.parametrize(
    "layer,code",
    [
        (
            'geom_segment(aes(xend=x+1,yend=y),arrow=grid::arrow(length=grid::unit(.1,"npc")))',
            "r_line_style",
        ),
        (
            'geom_segment(aes(xend=x+1,yend=y),linetype=2,arrow=grid::arrow(type="closed"))',
            "r_line_style",
        ),
        ('annotate("text", x=2,y=3,label="A") + geom_point()', "r_layer_count"),
        ('annotate("rect", xmin=-Inf,xmax=-Inf,ymin=-2,ymax=3)', "r_unbounded_rect"),
        ('annotate("rect", xmin=NA_real_,xmax=4,ymin=-2,ymax=3)', "r_missing_values"),
        ('annotate("rect", xmin=-2,xmax=3,ymin=Inf,ymax=Inf)', "r_unbounded_rect"),
        ("geom_point() + geom_abline() + scale_x_log10()", "r_coordinates"),
    ],
)
def test_unsupported_annotations_leave_just_the_source(tmp_path, layer, code):
    folder = tmp_path / "input"
    folder.mkdir()
    source = _plot(folder, _DATA + layer)
    original = source.read_bytes()
    result = chartdoc.open_source(source, folder / "chart.json")
    assert not result["ok"] and result["code"] == code
    assert source.read_bytes() == original and list(folder.iterdir()) == [source]


@pytest.mark.parametrize("variant", ["columns", "horizontal", "groups"])
def test_thresholds_either_side_of_bars_repaint_only_the_selected_layers(tmp_path, variant):
    bars = 'geom_col(aes(fill=g),position="dodge")' if variant == "groups" else "geom_col()"
    flip = " + coord_flip()" if variant == "horizontal" else ""
    source = _plot(
        tmp_path,
        """
d <- data.frame(k=rep(c("A","B","C"),each=2), y=c(-2,3,6,3,4,7), g=rep(c("one","two"),3))
p <- ggplot(d, aes(k, y)) + geom_hline(yintercept=1,colour="red") +
"""
        + bars
        + ' + geom_hline(yintercept=4,colour="blue",linetype="dashed")'
        + flip,
    )
    opened, _ = _round_trip(
        source,
        [_edit(0, "linestyle", "--"), _edit(1, "linestyle", "-"), _edit(1, "linewidth", 3)],
        """
d <- ggplot_build(printed[[1]])$data
stopifnot(nrow(d[[2]]) == 6L, d[[1]]$linetype == "44", d[[3]]$linetype == "solid")
stopifnot(d[[1]]$colour=="red", d[[3]]$colour=="blue", d[[1]]$linewidth==0.5)
""",
    )
    series = opened["chart"]["model"]["series"]
    axis = "x" if flip else "y"
    assert series[0]["reference_line"] == {axis: 1}
    assert series[-1]["reference_line"] == {axis: 4}
    assert all(s["kind"] == "bar" for s in series[1:-1])


@pytest.mark.parametrize("reverse", [False, True])
def test_steep_negative_and_flat_lines_preserve_their_dash_origins(tmp_path, reverse):
    source = _plot(
        tmp_path,
        _DATA
        + """
geom_point() + geom_abline(slope=c(-.8,50,0),intercept=c(7,-145,1.5),
                           linetype="twodash",colour=c("purple","blue","red"))
""".strip()
        + (" + scale_y_reverse()" if reverse else ""),
    )
    opened, _ = _round_trip(
        source,
        [_edit(1, "linestyle", "-"), _edit(2, "linewidth", 3), _edit(3, "color", "#867123")],
        """
d <- ggplot_build(printed[[1]])$data[[2]]
stopifnot(identical(d$slope,c(-.8,50,0)), identical(d$intercept,c(7,-145,1.5)))
stopifnot(identical(d$linetype,c("solid","twodash","twodash")))
""",
    )
    _, *lines = opened["chart"]["model"]["series"]
    sign = -1 if reverse else 1
    assert [line["reference_line"]["slope"] for line in lines] == [-0.8 * sign, 50 * sign, 0]


def _fill(n, prop, value):
    return dict(object=f"axes_0.fill_{n}", prop=prop, value=value)


def test_smooth_keeps_the_actual_grid_and_independent_fill_and_fit(tmp_path):
    source = _plot(
        tmp_path,
        _DATA + 'geom_point() + geom_smooth(method="lm",formula=y~x,n=17,alpha=.4)',
    )
    opened, edits = _round_trip(
        source,
        [
            _fill(0, "facecolor", "#A99233"),
            _fill(0, "alpha", 0.2),
            _edit(1, "color", "#154783"),
            _edit(1, "alpha", 0.6),
        ],
        """
d <- ggplot_build(printed[[1]])$data
stopifnot(all(d[[1]]$colour=="black"), is.na(d[[1]]$y[3]), nrow(d[[2]])==17L)
stopifnot(all(d[[2]]$colour=="#15478399"), all(d[[2]]$alpha==.2), all(d[[2]]$fill=="#A99233"))
stopifnot(identical(d[[2]]$x,seq(1,6,length.out=17L)))
""",
    )
    model = opened["chart"]["model"]
    point, band, fit = model["series"]
    columns = model["dataset"]["columns"]
    assert [point["kind"], band["kind"], fit["kind"]] == ["scatter", "band", "line"]
    assert len(columns[fit["x"]]) == len(columns[band["y2"]]) == 17
    assert columns[band["x"]] == columns[fit["x"]]
    assert all(e["layer"] == 2 for e in edits)


def test_smooth_brush_and_pen_can_each_be_hidden_without_hiding_the_other(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=c(1:5,1:4), y=c(1,3,3,NA,4,2,3,4,3), g=rep(c("A","B"),c(5,4)))
p <- ggplot(d, aes(x,y,group=g)) + geom_smooth(method="lm",formula=y~x,n=13)
""",
    )
    _, records = _round_trip(
        source,
        [_fill(0, "visible", False), _edit(1, "visible", False)],
        """
d <- ggplot_build(printed[[1]])$data[[1]]
alpha <- grDevices::col2rgb(d$colour, alpha=TRUE)[4,]
stopifnot(all(d$alpha[d$group==1]==0), all(alpha[d$group==1]==255))
stopifnot(all(d$alpha[d$group==2]==.4), all(alpha[d$group==2]==0))
""",
    )
    assert all(r["writable"] for r in records)


def test_ribbon_tracks_both_outlines_and_interior_gaps(tmp_path):
    source = _plot(
        tmp_path,
        _DATA + 'geom_ribbon(aes(ymin=y-.4,ymax=y+.5),colour="blue",fill="tan",alpha=.6)',
    )
    opened, _ = _round_trip(
        source,
        [_fill(0, "facecolor", "#227744"), _edit(0, "linestyle", "--")],
        """
d <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(is.na(d$ymin[3]), is.na(d$ymax[3]), all(d$fill=="#227744"), all(d$alpha==.6))
stopifnot(all(d$linetype=="44"), all(d$colour=="blue"))
""",
    )
    model = opened["chart"]["model"]
    band, edges = model["series"]
    assert model["dataset"]["columns"][band["x"]] == [1, 2, "", 4, 5, 6]
    assert model["dataset"]["columns"][edges["x"]].count("") == 3


@pytest.mark.parametrize(
    "geom",
    [
        'geom_area(colour="blue", fill="orchid",alpha=.4)',
        'geom_density(aes(y=after_stat(density)),colour="blue", fill="orchid",alpha=.4,n=64)',
    ],
    ids=["area", "density"],
)
def test_area_and_density_only_stroke_the_requested_boundary(tmp_path, geom):
    source = _plot(tmp_path, _DATA + geom)
    opened, _ = _round_trip(
        source,
        [_fill(0, "alpha", 0.6), _edit(0, "color", "#654321")],
        """
d <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(all(d$fill=="orchid"), all(d$alpha==.6), all(d$colour=="#654321"))
""",
    )
    model = opened["chart"]["model"]
    band, line = model["series"]
    columns = model["dataset"]["columns"]
    assert columns[band["y"]] == columns[line["y"]]
    if "density" in geom:
        assert len(columns[band["x"]]) == 64


def test_reference_preview_doubles_the_limits_without_claiming_axis_write_back(tmp_path):
    import json
    from xml.etree import ElementTree as ET

    from tavotto.rchart import svg
    from tests.test_chartdoc_r import _ok

    source = _plot(
        tmp_path,
        _DATA + "geom_point() + geom_hline(yintercept=3) + geom_vline(xintercept=4)",
    )
    opened, edited = tmp_path / "start.json", tmp_path / "zoom.json"
    _ok(chartdoc.open_source(source, opened))
    axis = json.loads(opened.read_bytes())["chart"]["model"]["axes"][0]
    edits = []
    for key in ("xlim", "ylim"):
        lo, hi = axis[key]
        pad = (hi - lo) / 2
        edits.append(dict(object="axes_0", prop=key, value=[lo - pad, hi + pad]))
    result = _ok(chartdoc.edit(opened, edits, edited))
    assert chartdoc.copy_status(result["copy"]["seq"], wait=120)["state"] == "refused"
    copy = tmp_path / "copy.R"
    assert not chartdoc.write_copy(edited, copy)["ok"] and not copy.exists()
    out = tmp_path / "zoom.svg"
    _ok(chartdoc.render(edited, out))
    root = ET.parse(out)
    x, y, width, height = axis["rect"]
    for i, dim, ends in [(1, 0, [x, x + width]), (2, 1, [y + height, y])]:
        path = root.find(f".//*[@id='axes_0.lines_{i}']/{svg._SVG}path")
        assert path is not None
        assert svg._numbers(path.get("d"))[dim::2] == pytest.approx(ends, abs=0.5)


def test_raster_export_keeps_the_saved_dash_origin_after_a_pen_and_range_change(tmp_path):
    from io import BytesIO
    from math import hypot

    from matplotlib.figure import Figure
    from PIL import Image

    from tavotto.engine import svgchart
    from tavotto.rchart import lines

    fig = Figure(figsize=(5, 4), dpi=72)
    ax = fig.add_axes((0.1, 0.1, 0.8, 0.8))
    ax.set_axis_off()
    ax.set(xlim=(0, 10), ylim=(-2, 8))
    line = svgchart._reference_line(
        ax,
        dict(color="red", linestyle="-", linewidth=1),
        1,
        reference=dict(slope=-0.65, intercept=6),
    )
    chartconnections.apply_dash_stroke(line, lines.stroke("dashed")["dash_stroke"], reference=True)
    line.set_linewidth(2)
    line.set_linestyle("--")
    ax.set(xlim=(-5, 15), ylim=(-7, 13))
    output = BytesIO()
    fig.savefig(output, format="png", dpi=288)
    image = Image.open(output).convert("RGB")
    # Sample the centre of every dash and gap along the visible part. The
    # first dash begins at x=-25, one full panel width left of the frame.
    span, rise = 864, 449.28
    step = 2 * 4 * 4 / 3
    count = 0
    for i in range(100):
        fraction = (i + 0.5) * step / hypot(span, rise)
        x, y = -252 + fraction * span, -77.76 + fraction * rise
        if 38 < x < 322 and 31 < y < 257:
            red, green, _ = image.getpixel((int(4 * x), int(4 * y)))
            assert red > 240 and (green < 40 if i % 2 == 0 else green > 240)
            count += 1
    assert count > 20
    for suffix in ("pdf", "eps"):
        fig.savefig(tmp_path / f"reference.{suffix}")
        assert (tmp_path / f"reference.{suffix}").stat().st_size > 100


def test_annotation_alone_keeps_the_original_last_gridline(tmp_path):
    source = _plot(tmp_path, 'p <- ggplot() + annotate("text", x=1, y=2, label="Read")')
    _round_trip(
        source,
        [dict(object="fig.texts_0", prop="text", value="Copy")],
        'stopifnot(ggplot_build(printed[[1]])$data[[1]]$label == "Copy")',
    )


def test_disconnected_horizontal_ribbons_keep_one_brush_per_original_group(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=rep(1:6,2),y=c(1,3,NA,4,3,6,3,5,NA,6,5,8),g=rep(c("A","B"),each=6))
p <- ggplot(d,aes(x,ymin=y-.6,ymax=y+.7,group=g)) +
    geom_ribbon(fill="tan",colour="blue",alpha=.4) + coord_flip()
""",
    )
    opened, _ = _round_trip(
        source,
        [_fill(0, "facecolor", "#AD3299"), _fill(0, "alpha", 0.6), _fill(1, "visible", False)],
        """
d <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(all(d$colour=="blue"), all(d$alpha[d$group==1]==.6), all(d$alpha[d$group==2]==0))
stopifnot(all(d$fill[d$group==1]=="#AD3299"), all(d$fill[d$group==2]=="tan"))
""",
    )
    model = opened["chart"]["model"]
    brushes = [s for s in model["series"] if s["kind"] == "region"]
    assert len(brushes) == 2
    for item in brushes:
        assert item["region"] == {"shape": "polygon"} and item["missing_rows"] == "break"
        for key in ("x", "y"):
            assert model["dataset"]["columns"][item[key]].count("") == 1


def test_fixed_rectangle_and_point_annotations_keep_their_separate_layers(tmp_path):
    source = _plot(
        tmp_path,
        _DATA
        + """
annotate("rect",xmin=1.5,xmax=4.5,ymin=-1,ymax=5,fill="salmon",alpha=.5) +
geom_point() + annotate("point",x=4,y=5,colour="purple",size=3)
""",
    )
    _, records = _round_trip(
        source,
        [
            dict(object="axes_0.barseries_0.bar_0", prop="facecolor", value="#856743"),
            _edit(1, "color", "#316CAA"),
        ],
        """
d <- ggplot_build(printed[[1]])$data
stopifnot(d[[1]]$fill=="#856743",d[[1]]$alpha==.5,d[[1]]$xmin==1.5,d[[1]]$ymin==-1)
stopifnot(all(d[[2]]$colour=="black"),d[[3]]$colour=="#316CAA")
""",
    )
    assert [record["layer"] for record in records] == [1, 3]


def test_hiding_or_fading_a_closed_ribbon_also_updates_its_outline(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=rep(1:7,2),y=c(1,2,3,2,3,2,4,2,3,4,3,4,3,5),g=rep(c("A","B"),each=7))
p <- ggplot(d,aes(x,y,group=g)) +
    geom_ribbon(aes(ymin=y-.35,ymax=y+.85),fill="tan",alpha=.45,
                colour="blue",outline.type="full",linewidth=.72)
""",
    )
    opened, _ = _round_trip(
        source,
        [
            _fill(0, "alpha", 0.2),
            _fill(0, "edgecolor", "#166388"),
            _fill(0, "linewidth", 1.8),
            _fill(1, "visible", False),
        ],
        """
d <- ggplot_build(printed[[1]])$data[[1]]
a <- d$group==1L
stroke <- grDevices::col2rgb(d$colour,alpha=TRUE)
stopifnot(all(d$fill=="tan"),all(d$alpha[a]==.2),all(d$alpha[!a]==0))
stopifnot(all(d$colour[a]=="#16638833"),all(stroke[4,!a]==0))
stopifnot(all(abs(d$linewidth[a]*ggplot2::.pt*.75-1.8)<1e-8),all(d$linewidth[!a]==.72))
""",
    )
    assert [s["kind"] for s in opened["chart"]["model"]["series"]] == ["region", "region"]


def test_adding_a_density_fill_keeps_its_unpainted_opacity(tmp_path):
    source = _plot(
        tmp_path,
        _DATA + 'geom_density(aes(y=after_stat(density)),colour="brown",alpha=.45,n=32)',
    )
    _round_trip(
        source,
        [_fill(0, "facecolor", "#DE984C")],
        """
d <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(all(d$fill=="#DE984C"),all(d$alpha==.45),all(d$colour=="brown"))
""",
    )


def test_unpainted_ribbon_boundaries_do_not_take_the_interleaved_points_owners(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=c(1,1,2,2,3,3),y=c(2,2,4,4,3,3),g=rep(c("B","A"),3))
m <- d[c(1,3,5),]
p <- ggplot(d,aes(x,y)) +
    geom_ribbon(data=m,aes(ymin=y-.5,ymax=y+.5),fill="tan") +
    geom_point(aes(group=g),size=7,alpha=.55,colour="blue")
""",
    )
    opened, _ = _round_trip(
        source,
        [_edit(0, "color", "#A54152"), _edit(1, "markersize", 14)],
        """d <- ggplot_build(printed[[1]])$data
stopifnot(all(d[[1]]$fill=="tan"),all(is.na(d[[1]]$colour)))
stopifnot(identical(d[[2]]$colour,rep(c("blue","#A54152"),3)))""",
    )
    band, first, second = opened["chart"]["model"]["series"]
    assert band["kind"] == "band"
    assert first["row_order"] == {"group": first["id"], "rows": [1, 3, 5]}
    assert second["row_order"] == {"group": first["id"], "rows": [0, 2, 4]}
