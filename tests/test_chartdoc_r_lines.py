"""R line and scatter documents, verified against the copy's own ggplot object."""

import json

import pytest

from tavotto import chartdoc
from tests.test_chartdoc_r import _ok, _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_multilayer import _round_trip


def _plot(folder, code):
    script = folder / "figure.R"
    script.write_text(f"library(ggplot2)\n{code}\nprint(p)\n", encoding="utf-8")
    return script


def _edit(n, prop, value):
    return dict(object=f"axes_0.lines_{n}", prop=prop, value=value)


def _value(path, n, prop):
    return chartdoc.values(json.loads(path.read_bytes()))[f"axes_0.lines_{n}"][prop]


def test_points_repaint_resize_and_change_shape_without_changing_the_data(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x = c(1, 3, 5, 7, 11), y = c(4, -6, 5, NA, 8))
p <- ggplot(d, aes(x, y)) + geom_point(colour="#345668", size=2.7, alpha=0.4)
""",
    )
    opened, records = _round_trip(
        source,
        [_edit(0, "color", "#16701A"), _edit(0, "marker", "s"), _edit(0, "markersize", 8)],
        """
points <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(all(points$shape == 22), all(points$alpha == 0.4))
stopifnot(identical(points$x, c(1, 3, 5, 7, 11)), identical(points$y, c(4, -6, 5, NA, 8)))
""",
    )
    assert all(r["writable"] and r["layer"] == 1 for r in records)
    assert opened["chart"]["model"]["series"][0]["kind"] == "scatter"
    for name in ("b.json", "c.json"):
        assert _value(tmp_path / name, 0, "marker") == "s"
        assert _value(tmp_path / name, 0, "markersize") == 8
        assert _value(tmp_path / name, 0, "color").lower() == "#16701a"


def test_paths_follow_row_order_and_group_specific_dashes(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(t = c(5,1,4,3,2,6), response = c(6,7,1,2,3,4), g = rep(c("A","B"),each=3))
p <- ggplot(d, aes(t, response, group=g)) + geom_path(linewidth=.7, linetype="dashed")
""",
    )
    opened, records = _round_trip(
        source,
        [_edit(0, "linestyle", ":"), _edit(1, "linewidth", 2.5), _edit(1, "color", "#914E99")],
        """
traces <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(identical(traces$x, c(5,1,4,3,2,6)))
stopifnot(all(traces$linewidth[1:3] == 0.7), all(traces$linetype[1:3] == "13"))
""",
    )
    columns = opened["chart"]["model"]["dataset"]["columns"]
    assert columns["x_g1"] == [5, 1, 4] and columns["x_g2"] == [3, 2, 6]
    assert {r["geometry"] for r in records} == {"paths"}
    assert _value(tmp_path / "c.json", 0, "linestyle") == ":"
    assert _value(tmp_path / "c.json", 1, "linewidth") == 2.5


def test_line_and_point_share_a_key_but_keep_independent_edits(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=1:9, y=c(4,-2,1,5,-6,4,-2,7,9), site=rep(c("Near","Far","East"),each=3))
p <- ggplot(d, aes(x, y, colour=site, linetype=site)) +
     geom_line(linewidth=1, alpha=.4) + geom_point(aes(shape=site), size=2.8, alpha=.6)
""",
    )
    opened, records = _round_trip(
        source,
        [_edit(0, "linewidth", 3), _edit(1, "color", "#256466"), _edit(3, "marker", "D")],
        """
layers <- ggplot_build(printed[[1]])$data
stopifnot(all(layers[[2]]$shape[layers[[2]]$group==1] == 18))
stopifnot(all(layers[[1]]$colour[layers[[1]]$group==2] == "#256466"))
stopifnot(!any(layers[[2]]$colour == "#256466"))
""",
    )
    model = opened["chart"]["model"]
    entries = opened["chart"]["binding"]["legend"][0]["entries"]
    assert [(e["series"], e["overlay"]) for e in entries] == [
        ("g1", ["l2_g1"]),
        ("g2", ["l2_g2"]),
        ("g3", ["l2_g3"]),
    ]
    assert [s["kind"] for s in model["series"]] == ["line"] * 3 + ["scatter"] * 3
    assert [r["layer"] for r in records] == [1, 1, 2]
    assert _value(tmp_path / "c.json", 3, "marker") == "D"


def test_grouped_lines_sort_keep_gaps_and_restore_log_and_reverse_values(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=c(6,4,1,3,2,5), y=c(-6,4,3,NA,-2,5))
p <- ggplot(d, aes(x,y)) + geom_line(lineend="round", linejoin="bevel") +
     scale_x_log10() + scale_y_reverse()
""",
    )
    opened, _ = _round_trip(
        source,
        [_edit(0, "color", "#12569A"), _edit(0, "linestyle", "--")],
        """
line <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(isTRUE(all.equal(line$x, log10(1:6))), is.na(line$y[3]))
""",
    )
    model = opened["chart"]["model"]
    axis, line = model["axes"][0], model["series"][0]
    assert line["missing_rows"] == "break"
    assert line["line_cap"] == "round" and line["line_join"] == "bevel"
    assert axis["xscale"] == "log" and axis["invert_y"]
    assert [v["value"] for v in axis["fixed_ticks"]["x"]["major"]] == pytest.approx([1, 3, 5])
    assert model["dataset"]["columns"]["x_g1"] == pytest.approx([1, 2, 3, 4, 5, 6])
    assert model["dataset"]["columns"]["value_g1"] == [3, -2, "", 4, 5, -6]


@pytest.mark.parametrize(
    "direction,x,y",
    [
        ("hv", [1, 2, 2, 3, 3], [4, 4, 2, 2, 5]),
        ("vh", [1, 1, 2, 2, 3], [4, 2, 2, 5, 5]),
        ("mid", [1, 1.5, 1.5, 2.5, 2.5, 3], [4, 4, 2, 2, 5, 5]),
    ],
)
def test_categorical_step_is_drawn_after_the_points(tmp_path, direction, x, y):
    source = _plot(
        tmp_path,
        f"""
d <- data.frame(x=c("Apr","Feb","Mar"), y=c(5,4,2))
d$x <- factor(d$x, levels=c("Feb","Mar","Apr"))
p <- ggplot(d, aes(x,y,group=1)) + geom_point(size=4) +
     geom_step(direction="{direction}", colour="#285773")
""",
    )
    opened, records = _round_trip(
        source,
        [_edit(1, "linewidth", 1.7)],
        """
step <- ggplot_build(printed[[1]])$data[[2]]
stopifnot(nrow(step)==3, identical(sort(step$y), c(2,4,5)))
""",
    )
    data = opened["chart"]["model"]["dataset"]["columns"]
    assert data["x_l2_g1"] == x and data["value_l2_g1"] == y
    assert records[0]["geometry"] == "steps"
    assert _value(tmp_path / "c.json", 1, "linewidth") == 1.7


def test_date_column_and_distinct_stroke_and_fill_survive_marker_change(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(day=as.Date("2024-01-02")+c(1,9,12,54,67,85,101,140,159),
                y=c(4,-2,1,5,-6,4,-2,7,9))
p <- ggplot(d,aes(day,y)) + geom_line() +
     geom_point(shape=21, fill="#DADADA", colour="#334455", size=3) +
     scale_x_date(date_breaks="1 month", date_labels="%b %d")
""",
    )
    opened, _ = _round_trip(
        source,
        [
            _edit(1, "marker", "^"),
            _edit(1, "markerfacecolor", "#216741"),
            _edit(1, "markersize", 9),
        ],
        """
points <- ggplot_build(printed[[1]])$data[[2]]
stopifnot(all(points$shape==24), all(points$fill=="#216741"), all(points$colour=="#334455"))
""",
    )
    model = opened["chart"]["model"]
    assert model["dataset"]["columns"]["x_g1"][0] == 19725
    assert model["axes"][0]["fixed_ticks"]["x"]["major"][0]["label"]
    assert _value(tmp_path / "c.json", 1, "marker") == "^"


@pytest.mark.parametrize(
    "scale,ticks",
    [
        ('breaks=c("East","North")', [(1, "North"), (3, "East")]),
        (
            'breaks=c("East","North"),labels=c("Harbour","North gate")',
            [(1, "North gate"), (3, "Harbour")],
        ),
        (
            'drop=FALSE,breaks=c("West","East","North")',
            [(1, "North"), (3, "East"), (4, "West")],
        ),
    ],
    ids=("sparse", "renamed", "empty-level"),
)
def test_sparse_ticks_keep_data_at_the_original_category_centres(tmp_path, scale, ticks):
    source = _plot(
        tmp_path,
        f"""
d <- data.frame(site=factor(c("North","East","South","East"),
                levels=c("North","South","East","West")), y=c(2,1,3,5))
p <- ggplot(d,aes(site,y)) + geom_point() + scale_x_discrete({scale})
""",
    )
    opened, _ = _round_trip(source, [_edit(0, "color", "#280561")])
    model = opened["chart"]["model"]
    assert model["dataset"]["columns"]["x_g1"] == [1, 3, 2, 3]
    actual = model["axes"][0]["named_ticks"]["x"]
    assert [(tick["value"], tick["label"]) for tick in actual] == ticks


def test_point_mapping_keeps_overlaps_and_links_common_symbol_and_opacity(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(time=c(1,1,1,2,3,4), signal=c(3,3,3,2,7,8), weight=c(3,2,1,3,2,1),
                ink=rep(c("#568721","#275AA1"), 3))
p <- ggplot(d,aes(time,signal,group=1)) +
     geom_point(aes(colour=I(ink),size=I(weight)), alpha=0.6)
""",
    )
    opened, records = _round_trip(
        source,
        [_edit(1, "marker", "s"), _edit(2, "color", "#802416"), _edit(5, "markersize", 8.5)],
        """
points <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(all(points$shape == 22))
stopifnot(identical(which(points$colour == "#802416"), 3L))
stopifnot(all(points$size[1:5] == c(3,2,1,3,2)))
stopifnot(all(points$x == c(1,1,1,2,3,4)), all(points$y == c(3,3,3,2,7,8)))
""",
    )
    series = opened["chart"]["model"]["series"]
    assert len(series) == 6
    shared = {"marker": "g1", "alpha": "g1"}
    assert all(s["style_sources"] == shared for s in series[1:])
    assert records[0]["affected"] == [f"axes_0.lines_{i}" for i in range(6)]
    assert records[1]["locators"][0]["rows"] == [3]
    assert all(_value(tmp_path / "c.json", n, "marker") == "s" for n in range(6))
    assert _value(tmp_path / "c.json", 5, "markersize") == 8.5
    reopened = json.loads((tmp_path / "c.json").read_bytes())["chart"]["model"]
    assert [s["id"] for s in reopened["series"]] == [s["id"] for s in series]
    assert all(s["style_sources"] == shared for s in reopened["series"][1:])
    assert reopened["dataset"] == opened["chart"]["model"]["dataset"]


def test_later_point_run_can_change_the_shared_size_and_only_its_own_shape(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=1:9, y=c(-1,2,5,3,7,1,3,8,0), symbol=c(0,1,2,2,2,3,4,5,6))
p <- ggplot(d,aes(x,y)) + geom_point(aes(shape=I(symbol)), size=2, colour="#15678A")
""",
    )
    opened, records = _round_trip(
        source,
        [_edit(2, "markersize", 9), _edit(2, "marker", "v")],
        """
points <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(all(points$shape == c(0,1,6,6,6,3,4,5,6)))
stopifnot(all(abs((points$size * ggplot2::.pt + points$stroke * ggplot2::.stroke / 2) * .75 - 9) < 1e-8))
""",
    )
    series = opened["chart"]["model"]["series"]
    assert len(series) == 7
    assert all(s["style_sources"]["markersize"] == "g1" for s in series[1:])
    assert records[0]["affected"] == [f"axes_0.lines_{i}" for i in range(7)]
    assert records[1]["affected"] == ["axes_0.lines_2"]
    assert records[1]["locators"][0]["rows"] == [3, 4, 5]
    assert all(_value(tmp_path / "c.json", n, "markersize") == 9 for n in range(7))


def test_making_neighbouring_runs_identical_keeps_their_row_boundaries_on_reopen(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=1:5, y=c(-3,4,-1,3,6),
                ink=c("#135477","#135477","#A53642","#135477","#135477"))
p <- ggplot(d,aes(x,y,colour=I(ink))) + geom_point()
""",
    )
    opened, records = _round_trip(
        source,
        [_edit(1, "color", "#135477")],
        """
points <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(all(points$colour == "#135477"), all(points$x == 1:5))
""",
    )
    assert records[0]["locators"][0]["rows"] == [3]
    reopened = json.loads((tmp_path / "c.json").read_bytes())
    for doc in (opened, reopened):
        model = doc["chart"]["model"]
        columns = model["dataset"]["columns"]
        assert [columns[s["x"]] for s in model["series"]] == [[1, 2], [3], [4, 5]]


def test_equivalent_colours_share_a_run_and_an_empty_face_uses_the_visible_opacity(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=1:4, y=c(3,4,2,-1), ink=c("red","#FF0000","#34788880","#34788880"))
p <- ggplot(d,aes(x,y,group=1)) + geom_point(aes(colour=I(ink)), shape=21, size=3)
""",
    )
    opened, records = _round_trip(
        source,
        [_edit(1, "markerfacecolor", "#0A394E")],
        """
points <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(all(points$fill == c("#0A394E","#0A394E","#0A394E80","#0A394E80")))
stopifnot(all(points$colour == c("red","#FF0000","#34788880","#34788880")))
""",
    )
    series = opened["chart"]["model"]["series"]
    assert len(series) == 2
    assert series[1]["style_sources"]["markerfacecolor"] == "g1"
    assert records[0]["affected"] == ["axes_0.lines_0", "axes_0.lines_1"]
    assert _value(tmp_path / "c.json", 1, "markerfacecolor").lower() == "#0a394e"


def test_point_style_limit_counts_runs_across_layers_and_leaves_no_artifact(tmp_path):
    folder = tmp_path / "source"
    folder.mkdir()
    source = _plot(
        folder,
        """
d <- data.frame(x=1:129, y=rep(3:5,43), ink=rep(c("red","blue"),length.out=129))
p <- ggplot(d,aes(x,y,colour=I(ink))) + geom_point() + geom_point(size=3)
""",
    )
    original = source.read_bytes()
    result = chartdoc.open_source(source, folder / "chart.json")
    assert not result["ok"] and result["code"] == "r_point_style_limit"
    assert result["params"] == {"limit": 256}
    assert source.read_bytes() == original and list(folder.iterdir()) == [source]


@pytest.mark.parametrize(
    "x,y,scale,axis",
    [
        ("c(0,1,3,10)", "c(2,5,7,3)", "+ scale_x_log10()", "x"),
        ("1:4", "c(1,2,Inf,4)", "", "y"),
    ],
)
def test_infinite_coordinates_cannot_be_replaced_by_current_axis_limits(
    tmp_path, x, y, scale, axis
):
    folder = tmp_path / "source"
    folder.mkdir()
    source = _plot(
        folder,
        f"p <- ggplot(data.frame(x={x},y={y}), aes(x,y)) + geom_point() {scale}",
    )
    original = source.read_bytes()
    result = chartdoc.open_source(source, folder / "chart.json")
    assert not result["ok"] and result["code"] == "r_nonfinite_coordinate"
    assert result["params"] == {"axis": axis}
    assert source.read_bytes() == original and list(folder.iterdir()) == [source]


@pytest.mark.parametrize(
    "geom,code",
    [
        ("geom_point(aes(colour=g, size=I(x)))", "r_point_legend_style"),
        ('geom_point(shape="A")', "r_shape_unrecognised"),
        ('geom_point(position="jitter")', "r_geometry_unrecognised"),
        ("geom_path(arrow=grid::arrow())", "r_line_style"),
        ("geom_line(aes(colour=I(ink)), group=1)", "r_line_style"),
        ("geom_point(aes(colour=x))", "r_multiple_legends"),
    ],
)
def test_unrepresentable_traces_leave_only_the_original_script(tmp_path, geom, code):
    folder = tmp_path / "source"
    folder.mkdir()
    source = _plot(
        folder,
        f"""
d <- data.frame(x=1:4, y=c(1,5,-2,7), g=c("A","B","B","A"), ink=rep(c("red","blue"),2))
p <- ggplot(d,aes(x,y)) + {geom}
""",
    )
    original = source.read_bytes()
    result = chartdoc.open_source(source, folder / "chart.json")
    assert not result["ok"] and result["code"] == code
    assert source.read_bytes() == original
    assert list(folder.iterdir()) == [source]


def test_blocked_line_edits_leave_colour_writable_and_never_write_a_partial_copy(tmp_path):
    source = _plot(tmp_path, "p <- ggplot(data.frame(x=1:4, y=4:1), aes(x,y)) + geom_line()")
    original = source.read_bytes()
    chart, changed = tmp_path / "chart.json", tmp_path / "changed.json"
    _ok(chartdoc.open_source(source, chart))
    result = _ok(
        chartdoc.edit(chart, [_edit(0, "color", "#123456"), _edit(0, "visible", False)], changed)
    )
    assert [(r["writable"], r["reason"]) for r in result["records"]] == [
        (True, ""),
        (False, "r_trace_style_unsupported"),
    ]
    status = chartdoc.copy_status(result["copy"]["seq"], wait=120)
    assert (status["state"], status["code"]) == ("refused", "r_trace_style_unsupported")
    out = tmp_path / "other.R"
    assert not chartdoc.write_copy(changed, out)["ok"]
    assert source.read_bytes() == original and not out.exists()


def test_missing_category_and_literal_na_keep_distinct_positions_and_the_same_label(tmp_path):
    from tavotto import chartdoc_r

    source = _plot(
        tmp_path,
        """
d <- data.frame(site=c(NA, "NA", "A", "B"), y=c(3,1,4,6))
p <- ggplot(d, aes(site,y)) + geom_point()
""",
    )
    opened, _ = _round_trip(
        source,
        [_edit(0, "color", "#435821")],
        """
sites <- printed[[1]]$data$site
stopifnot(is.na(sites[1]), identical(sites[2], "NA"))
""",
    )
    scale = chartdoc_r._facts(source)["axes"]["x"]
    assert scale["categories"] == ["A", "B", "NA", None]
    assert scale["labels"] == ["A", "B", "NA", "NA"]
    model = opened["chart"]["model"]
    assert model["dataset"]["columns"]["x_g1"] == [4, 3, 1, 2]
    assert [t["label"] for t in model["axes"][0]["named_ticks"]["x"]] == scale["labels"]


def test_missing_tick_labels_are_printed_on_both_numeric_axes(tmp_path):
    source = _plot(
        tmp_path,
        """
p <- ggplot(data.frame(x=1:3, y=c(2,3,1)), aes(x,y)) + geom_line() +
     scale_x_continuous(breaks=1:3, labels=c("One", NA, "Three")) +
     scale_y_continuous(breaks=1:3, labels=c(NA, "Two", "Three"))
""",
    )
    opened, _ = _round_trip(source, [_edit(0, "linewidth", 2)])
    ticks = opened["chart"]["model"]["axes"][0]["named_ticks"]
    assert [t["label"] for t in ticks["x"]] == ["One", "NA", "Three"]
    assert [t["label"] for t in ticks["y"]] == ["NA", "Two", "Three"]


def _strokes(path, ink):
    from xml.etree import ElementTree as ET

    paths = ET.parse(path).findall(".//{*}path")
    return [p.get("d") for p in paths if "stroke: " + ink in p.get("style", "")]


def test_cross_marks_keep_both_coats_of_ink_at_the_intersection(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=1:2, y=1:2, code=c(3,4))
p <- ggplot(d, aes(x,y,group=1)) +
    geom_point(aes(shape=I(code)), colour="#EE3344", alpha=.5, stroke=2, size=8)
""",
    )
    _round_trip(
        source,
        [_edit(0, "marker", "x"), _edit(1, "markersize", 18)],
        """
points <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(all(points$shape == 4), all(points$alpha == .5))
""",
    )
    for name in ("a.svg", "b.svg", "c.svg"):
        strokes = _strokes(tmp_path / name, "#ee3344")
        assert [d.count("L") for d in strokes] == [1, 1, 1, 1]


def test_bottom_tick_below_the_panel_is_not_also_an_x_label(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(hour=c(6,4,5), pressure=c(4.2,5.2,5.8))
p <- ggplot(d, aes(hour,pressure)) + geom_line() +
    scale_x_continuous(breaks=4:6) +
    scale_y_continuous(limits=c(4,6), breaks=4:6, expand=expansion(mult=0)) +
    theme_classic(base_size=12)
""",
    )
    opened, _ = _round_trip(source, [_edit(0, "color", "#113A70")])
    ticks = opened["chart"]["model"]["axes"][0]["named_ticks"]
    for dim in ("x", "y"):
        assert [t["label"] for t in ticks[dim]] == ["4", "5", "6"]


def test_only_a_missing_value_starts_a_fresh_stroke_on_a_translucent_path(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=c(1,3,1,NA,1,3), y=c(1,3,1,NA,1,3))
p <- ggplot(d, aes(x,y,group=1)) + geom_path(colour="#0044EE", alpha=.5, linewidth=3)
""",
    )
    opened, _ = _round_trip(
        source,
        [_edit(0, "linestyle", "--")],
        """
data <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(is.na(data$x[4]), all(data$alpha == .5), all(data$linetype == "44"))
""",
    )
    assert len(opened["chart"]["model"]["series"]) == 1
    for name in ("a.svg", "b.svg", "c.svg"):
        # The first run doubles back over itself but is still just one stroke.
        strokes = _strokes(tmp_path / name, "#0044ee")
        assert [d.count("L") for d in strokes] == [2, 1]


def test_changing_only_a_colour_keeps_a_point_without_ink_invisible(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=1:3, y=c(3, 6, 4), site=c("A", "B", "C"))
p <- ggplot(d, aes(x, y, group=site)) +
    geom_point(shape=21, stroke=0, fill=NA, alpha=.5, size=4)
""",
    )
    _round_trip(
        source,
        [_edit(0, "color", "#BA476A"), _edit(1, "alpha", 0.6)],
        """
data <- ggplot_build(printed[[1]])$data[[1]]
rgba <- col2rgb(scales::alpha(data$fill, data$alpha), alpha=TRUE)
stopifnot(all(rgba[,1] == c(186, 71, 106, 0)), all(rgba[,2] == c(255, 255, 255, 153)))
stopifnot(is.na(data$fill[3]), data$alpha[3] == .5)
""",
    )
    for name in ("b.json", "c.json"):
        assert _value(tmp_path / name, 0, "color").lower() == "#ba476a"
        assert [_value(tmp_path / name, n, "alpha") for n in range(3)] == [0, 0.6, 0]


def test_recolouring_a_copy_updates_its_combined_key_in_the_same_order(tmp_path):
    first = tmp_path / "first"
    first.mkdir()
    source = _plot(
        first,
        """
d <- data.frame(x=rep(1:3,2), y=c(2,4,1,3,2,7), site=rep(c("A","B"),each=3))
p <- ggplot(d,aes(x,y,colour=site)) + geom_line() + geom_point(size=3)
""",
    )
    original = source.read_bytes()
    a, b = first / "a.json", first / "b.json"
    _ok(chartdoc.open_source(source, a))
    result = _ok(chartdoc.edit(a, [_edit(0, "color", "#B08008"), _edit(0, "linewidth", 2.5)], b))
    assert chartdoc.copy_status(result["copy"]["seq"], wait=120)["state"] == "ok"
    copy = tmp_path / "first-copy.R"
    _ok(chartdoc.write_copy(b, copy))
    _round_trip(
        copy,
        [_edit(0, "color", "#334592")],
        """
layers <- ggplot_build(printed[[1]])$data
line <- layers[[1]][layers[[1]]$group==1, ]
stopifnot(all(line$colour == "#334592"), all(abs(line$linewidth * ggplot2::.pt * .75 - 2.5) < 1e-8))
stopifnot(!any(layers[[2]]$colour %in% c("#334592", "#B08008")))
""",
    )
    svg = (tmp_path / "redrawn.svg").read_text(encoding="utf-8")
    assert svg.count("#334592") == 2 and "#B08008" not in svg
    assert source.read_bytes() == original


def test_an_outlined_point_writes_colour_and_fill_but_no_separate_edge_override(tmp_path):
    source = _plot(
        tmp_path,
        """
p <- ggplot(data.frame(x=1:3, y=c(4,7,2)), aes(x,y)) +
    geom_point(shape=21, colour="#334455", fill="#DADADA", size=3)
""",
    )
    original = source.read_bytes()
    _round_trip(
        source,
        [_edit(0, "color", "#AB2481"), _edit(0, "markerfacecolor", "#306349")],
        """
points <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(all(points$colour == "#AB2481"), all(points$fill == "#306349"))
""",
    )
    blocked = tmp_path / "blocked.json"
    edits = [_edit(0, "markeredgecolor", "#AB2481"), _edit(0, "markerfacecolor", "#306349")]
    result = _ok(chartdoc.edit(tmp_path / "a.json", edits, blocked))
    assert [(r["writable"], r["reason"]) for r in result["records"]] == [
        (False, "r_trace_style_unsupported"),
        (True, ""),
    ]
    status = chartdoc.copy_status(result["copy"]["seq"], wait=120)
    assert (status["state"], status["code"]) == ("refused", "r_trace_style_unsupported")
    out = tmp_path / "partial.R"
    assert not chartdoc.write_copy(blocked, out)["ok"]
    assert source.read_bytes() == original and not out.exists()


def test_opacity_does_not_erase_colour_choices_or_turn_blank_ink_white(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=1:4, y=c(3,6,4,7), site=LETTERS[1:4],
                edge=c("#26445F","#26445F","transparent","#26445F"),
                face=c("#BA476A","transparent","#BA476A",NA))
p <- ggplot(d, aes(x,y,group=site)) +
     geom_point(aes(colour=I(edge), fill=I(face)), shape=21, size=4)
""",
    )
    _round_trip(
        source,
        [_edit(0, "alpha", 0), _edit(1, "alpha", 0.5), _edit(2, "alpha", 0.5)],
        """
points <- ggplot_build(printed[[1]])$data[[1]]
opacity <- function(ink) col2rgb(scales::alpha(ink, points$alpha), alpha=TRUE)[4,]
stopifnot(points$colour[1] == "#26445F", points$fill[1] == "#BA476A")
stopifnot(all(opacity(points$colour) == c(0,128,0,255)))
stopifnot(all(opacity(points$fill) == c(0,0,128,0)))
""",
    )
    for name in ("b.json", "c.json"):
        assert _value(tmp_path / name, 0, "color").lower() == "#26445f"
        assert _value(tmp_path / name, 0, "markerfacecolor").lower() == "#ba476a"
        assert [_value(tmp_path / name, n, "alpha") for n in range(4)] == [0, 0.5, 0.5, 1]
