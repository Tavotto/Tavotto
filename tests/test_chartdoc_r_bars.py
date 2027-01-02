"""Compare computed bar extents and the R copy, including its original row identity."""

import pytest

from tavotto import chartdoc
from tests.test_chartdoc_r import _ok, _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_multilayer import _round_trip

_GROUP = "axes_0.barseries_0"


def _plot(folder, data, layers):
    script = folder / "bars.R"
    script.write_text(
        f"library(ggplot2)\nd <- data.frame({data})\np <- ggplot(d, {layers}\nprint(p)\n",
        encoding="utf-8",
    )
    return script


def _paint(obj=_GROUP, value="#34785B"):
    return dict(object=obj, prop="facecolor", value=value)


@pytest.mark.parametrize("values", ["-6,3,-2", "6,3,2"])
def test_fixed_fill_changes_the_series_and_keeps_an_individual_paint(tmp_path, values):
    source = _plot(tmp_path, f"x=letters[1:3],y=c({values})", 'aes(x,y)) + geom_col(fill="gold")')
    _round_trip(
        source,
        [_paint(), _paint(_GROUP + ".bar_0", "#B73729")],
        """b <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(identical(b$fill, c("#B73729", "#34785B", "#34785B")))""",
    )


def test_fixed_outline_keeps_series_and_individual_colours_separate(tmp_path):
    source = _plot(
        tmp_path,
        "x=letters[1:3],y=c(-3,1,-2)",
        'aes(x,y)) + geom_col(colour="grey30",linewidth=.6)',
    )
    _round_trip(
        source,
        [
            dict(object=_GROUP, prop="edgecolor", value="#B33466"),
            dict(object=_GROUP + ".bar_0", prop="edgecolor", value="#257884"),
        ],
        """b <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(identical(b$colour, c("#257884","#B33466","#B33466")))""",
    )


def test_hollow_bars_keep_their_outlines_and_empty_fills(tmp_path):
    source = _plot(
        tmp_path,
        'x=c("D","A"),y=c(-3,6)',
        'aes(x,y)) + geom_col(fill="transparent",colour="#283950")',
    )
    _round_trip(
        source,
        [
            dict(object=_GROUP, prop="edgecolor", value="#B33466"),
            dict(object=_GROUP + ".bar_0", prop="edgecolor", value="#257884"),
        ],
        """b <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(identical(b$colour, c("#B33466","#257884")), all(b$fill == "transparent"))""",
    )


def _read_only(folder, name):
    output = folder / "data.json"
    result = chartdoc.set_data(folder / "a.json", name, 0, 19, output)
    assert not result["ok"] and result["code"] == "chart_data_results_only"
    assert result["params"] == {"column": name} and not output.exists()


@pytest.mark.parametrize(
    "position,base,end",
    [
        ("stack", [-4, 2, 0], [-6, 8, -1]),
        ("fill", [-2 / 3, 1 / 4, 0], [-1, 1, -1]),
    ],
)
def test_mixed_sign_stacks_keep_both_signed_ends(tmp_path, position, base, end):
    source = _plot(
        tmp_path,
        'x=rep(letters[1:3],2),y=c(-2,6,-1,-4,2,8),g=rep(c("a","b"),each=3)',
        f'aes(x,y,fill=g)) + geom_col(position="{position}")',
    )
    opened, _ = _round_trip(source, [_paint()])
    model = opened["chart"]["model"]
    series, columns = model["series"][0], model["dataset"]["columns"]
    assert columns[series["baseline_column"]] == pytest.approx(base)
    assert columns[series["y"]] == pytest.approx(end)
    _read_only(tmp_path, series["baseline_column"])


def test_repeated_category_within_a_stack_repaints_only_the_chosen_segment(tmp_path):
    source = _plot(tmp_path, 'x=c("B","A","A"),y=c(3,2,6)', "aes(x,y)) + geom_col()")
    _, records = _round_trip(
        source,
        [_paint(_GROUP + ".bar_1")],
        'stopifnot(identical(which(ggplot_build(printed[[1]])$data[[1]]$fill=="#34785B"), 3L))',
    )
    assert records[0]["locators"] == [dict(category="A", group=None, row=3)]


def test_missing_category_is_neither_the_whole_group_nor_the_literal_na(tmp_path):
    source = _plot(
        tmp_path,
        'x=c(NA,"A","NA","B"),y=c(1,4,3,5)',
        "aes(x,y)) + geom_col() + coord_flip()",
    )
    _, records = _round_trip(
        source,
        [_paint(_GROUP + ".bar_3", "#AC3792"), _paint(_GROUP + ".bar_2", "#247B53")],
        """d <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(identical(which(d$fill=="#AC3792"),1L), identical(which(d$fill=="#247B53"),3L))""",
    )
    assert [r["locators"] for r in records] == [
        [dict(category=None, group=None, row=1)],
        [dict(category="NA", group=None, row=3)],
    ]


def test_missing_fill_is_a_mapped_level_even_when_two_labels_say_na(tmp_path):
    source = _plot(
        tmp_path,
        'x=rep(letters[1:2],2),y=c(2,3,1,4),g=c("NA","NA",NA,NA)',
        'aes(x,y,fill=g)) + geom_col(position="dodge")',
    )
    missing = "axes_0.barseries_1"
    _, records = _round_trip(
        source,
        [_paint(_GROUP, "#843677"), _paint(missing, "#247B53"), _paint(missing + ".bar_0")],
        """d <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(identical(d$fill,c("#843677","#843677","#34785B","#247B53")))""",
    )
    assert records[0]["locators"][0]["group"] == "NA"
    assert records[1]["locators"][0]["missing_group"]
    assert records[2]["locators"] == [dict(category="a", group=None, missing_group=True)]


def test_numeric_bars_use_the_unsorted_build_row_even_across_missing_values(tmp_path):
    source = _plot(
        tmp_path,
        "t=c(8.2,3,1.25,4.1),v=c(-5,NA,8,-3)",
        "aes(t,v)) + geom_col(na.rm=TRUE,width=.64)",
    )
    opened, records = _round_trip(
        source,
        [_paint(_GROUP + ".bar_0")],
        'stopifnot(identical(which(ggplot_build(printed[[1]])$data[[1]]$fill=="#34785B"), 3L))',
    )
    assert records[0]["locators"] == [dict(category=None, group=None, row=3)]
    assert opened["chart"]["model"]["dataset"]["columns"]["x_g1"] == pytest.approx([1.25, 4.1, 8.2])


@pytest.mark.parametrize("flip", [False, True])
def test_date_bars_keep_calendar_ticks_and_move_only_the_chosen_label(tmp_path, flip):
    source = _plot(
        tmp_path,
        'day=as.Date("2024-01-01")+c(10,3,17,24),n=c(5,2,4,6),tag=LETTERS[1:4]',
        'aes(day,n)) + geom_col(width=4,fill="#246579") + '
        "geom_errorbar(aes(ymin=n-.4,ymax=n+.4),width=1.5) + "
        "geom_text(aes(y=n+1,label=tag),size=3) + "
        'scale_x_date(breaks=sort(d$day),date_labels="%m-%d") + '
        "scale_y_continuous(limits=c(0,9))" + (" + coord_flip()" if flip else ""),
    )
    # Days since 1970-01-01, including a drag between whole dates.
    target = [19734.75, 7.25]
    if flip:
        target.reverse()
    opened, records = _round_trip(
        source,
        [
            _paint(_GROUP + ".bar_1"),
            dict(object="fig.texts_1", prop="pos_data", value=target),
        ],
        """layers <- ggplot_build(printed[[1]])$data
days <- as.numeric(as.Date("2024-01-01")) + c(10,3,17,24)
stopifnot(all(layers[[1]]$x == days), all(layers[[2]]$x == days),
          identical(which(layers[[1]]$fill=="#34785B"), 1L),
          all(layers[[3]]$x == replace(days,2,19734.75)),
          all(layers[[3]]$y == c(6,7.25,5,7)))""",
    )
    model = opened["chart"]["model"]
    dim = "y" if flip else "x"
    column = model["series"][0][dim]
    assert model["dataset"]["columns"][column] == [19726, 19733, 19740, 19747]
    ticks = model["axes"][0]["fixed_ticks"][dim]["major"]
    assert [(t["value"], t["label"]) for t in ticks] == [
        (19726, "01-04"),
        (19733, "01-11"),
        (19740, "01-18"),
        (19747, "01-25"),
    ]
    assert records[0]["locators"] == [dict(category=None, group=None, row=1)]
    assert records[1]["locators"][0]["row"] == 2 and records[1]["after"] == target


@pytest.mark.parametrize("position", ["stack", "dodge"])
def test_grouped_histogram_uses_stat_bins_including_empty_bins(tmp_path, position):
    source = _plot(
        tmp_path,
        'v=c(.1,.5,1.1,1.3,.8,2.2,3.7),g=c(rep("lo",4),rep("hi",3))',
        f'aes(v,fill=g)) + geom_histogram(binwidth=1,boundary=0,position="{position}")',
    )
    opened, _ = _round_trip(source, [_paint(_GROUP + ".bar_2")])
    assert [s["kind"] for s in opened["chart"]["model"]["series"]] == ["bar", "bar"]
    assert len(opened["chart"]["model"]["dataset"]["columns"]["x_g1"]) == 4


def test_histogram_custom_breaks_keep_each_bin_width(tmp_path):
    source = _plot(
        tmp_path,
        "v=c(1,2,3,5,5,6,8,9,12)",
        "aes(v)) + geom_histogram(breaks=c(0,2,5,12))",
    )
    opened, _ = _round_trip(source, [_paint()])
    model = opened["chart"]["model"]
    assert model["dataset"]["columns"][model["series"][0]["width_column"]] == [2, 3, 7]
    _read_only(tmp_path, model["series"][0]["width_column"])


@pytest.mark.parametrize("flip", ["", " + coord_flip()"], ids=["vertical", "horizontal"])
def test_nonuniform_stacked_histograms_keep_widths_and_offsets(tmp_path, flip):
    source = _plot(
        tmp_path,
        'v=c(1,3,6,7,10,1,2.5,4,6,9),g=rep(c("a","b"),each=5)',
        "aes(v,fill=g)) + geom_histogram(breaks=c(0,2,5,12))" + flip,
    )
    opened, _ = _round_trip(source, [_paint(_GROUP + ".bar_1")])
    model = opened["chart"]["model"]
    series, columns = model["series"][0], model["dataset"]["columns"]
    assert (series.get("orientation") == "horizontal") == bool(flip)
    assert columns[series["width_column"]] == [2, 3, 7]
    assert columns[series["baseline_column"]] == [1, 2, 2]
    assert columns[series["x" if flip else "y"]] == [2, 3, 5]
    _read_only(tmp_path, series["width_column"])
    _read_only(tmp_path, series["baseline_column"])


@pytest.mark.parametrize(
    "layers",
    [
        'aes(x,y,fill=g)) + geom_col(position="dodge") + coord_flip()',
        'aes(y,x,fill=g)) + geom_col(position="dodge",orientation="y")',
        'aes(x,y,fill=g)) + geom_col(position="dodge") + '
        'scale_x_discrete(limits=c("A","B","C","D"),drop=FALSE,breaks=c("C","A"),'
        'labels=c("gamma","alpha")) + coord_flip()',
    ],
    ids=["coordinate", "orientation", "unlabelled-category"],
)
def test_horizontal_dodge_writes_the_same_category_and_group(tmp_path, layers):
    source = _plot(
        tmp_path,
        'x=rep(c("C","A","B"),2),y=c(6,-2,1,-3,-2,4),g=rep(c("p","q"),each=3)',
        layers,
    )
    opened, records = _round_trip(
        source,
        [_paint(_GROUP + ".bar_1")],
        'stopifnot(identical(which(ggplot_build(printed[[1]])$data[[1]]$fill=="#34785B"), 3L))',
    )
    model = opened["chart"]["model"]
    assert model["series"][0]["orientation"] == "horizontal"
    assert model["axes"][0]["xlabel"] == "y" and model["axes"][0]["ylabel"] == "x"
    assert records[0]["locators"] == [dict(category="B", group="p")]


def test_flipping_horizontal_bars_back_keeps_the_original_category_axis(tmp_path):
    source = _plot(
        tmp_path,
        'x=rep(c("B","A","C"),2),y=c(2,5,7,4,6,8),g=rep(c("p","q"),each=3)',
        'aes(y,x,fill=g)) + geom_col(position="dodge",orientation="y") + coord_flip()',
    )
    opened, records = _round_trip(
        source,
        [_paint(_GROUP + ".bar_1")],
        'stopifnot(identical(which(ggplot_build(printed[[1]])$data[[1]]$fill=="#34785B"), 1L))',
    )
    model = opened["chart"]["model"]
    assert model["series"][0].get("orientation", "vertical") == "vertical"
    assert model["axes"][0]["xlabel"] == "x" and model["axes"][0]["ylabel"] == "y"
    assert records[0]["locators"] == [dict(category="B", group="p", row=1)]


def test_horizontal_stacked_histogram_keeps_value_axis_and_baselines(tmp_path):
    source = _plot(
        tmp_path,
        'v=c(1,2,2,4,5,6,1,1,2,4,5,5),g=rep(c("low","high"),each=6)',
        'aes(y=v,fill=g)) + geom_histogram(orientation="y",binwidth=2,boundary=0)',
    )
    opened, _ = _round_trip(source, [_paint()])
    model = opened["chart"]["model"]
    s = model["series"][0]
    assert s["orientation"] == "horizontal"
    assert model["dataset"]["columns"][s["baseline_column"]] == [3, 1, 2]


def test_flipping_the_copy_only_is_a_picture_mismatch(tmp_path, monkeypatch):
    source = _plot(tmp_path, "x=letters[1:3],y=c(1,2,3)", "aes(x,y)) + geom_col()")
    original = source.read_bytes()
    opened, edited = tmp_path / "a.json", tmp_path / "b.json"
    _ok(chartdoc.open_source(source, opened))
    _ok(chartdoc.edit(opened, [_paint()], edited))
    real = chartdoc._check_copy

    def flipped(document, adapter, copied, home):
        lines = copied.read_text("utf-8").splitlines()
        at = max(i for i, line in enumerate(lines) if line == "print(p)")
        lines.insert(at, "p <- p + ggplot2::coord_flip()")
        copied.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return real(document, adapter, copied, home)

    monkeypatch.setattr(chartdoc, "_check_copy", flipped)
    copy = tmp_path / "bad.R"
    result = chartdoc.write_copy(edited, copy)
    assert not result["ok"] and result["code"] == "r_copy_differs"
    assert [(r["writable"], r["reason"]) for r in result["records"]] == [(False, "r_copy_differs")]
    assert not copy.exists() and source.read_bytes() == original


def test_translucent_histograms_keep_the_legend_and_fill_opacity_after_edits(tmp_path):
    source = _plot(
        tmp_path,
        'v=c(1,2,2,4,6,1,2,5,5,6),g=rep(c("one","two"),each=5)',
        'aes(v,fill=g)) + geom_histogram(position="identity",binwidth=2,boundary=0,alpha=.5)',
    )
    opened, _ = _round_trip(source, [_paint()])
    for series in opened["chart"]["model"]["series"]:
        assert series["style"]["fill_opacity"] == pytest.approx(128 / 255)
    mixed = tmp_path / "mixed"
    mixed.mkdir()
    source = _plot(
        mixed,
        "x=letters[1:3],y=c(1,2,3)",
        "aes(x,y)) + geom_col(alpha=c(.5,.4,.5))",
    )
    original = source.read_bytes()
    result = chartdoc.open_source(source, mixed / "document.json")
    assert not result["ok"] and result["code"] == "r_translucent_bars" and not result["params"]
    assert list(mixed.iterdir()) == [source] and source.read_bytes() == original


def test_empty_bin_remains_addressable_without_drawing_a_spurious_stroke(tmp_path):
    source = _plot(
        tmp_path,
        "v=c(.1,.3,2.6,2.8,3.5)",
        'aes(v)) + geom_histogram(binwidth=1,boundary=0,colour="black")',
    )
    original = source.read_bytes()
    opened, _ = _round_trip(source, [_paint()])
    bars = chartdoc.values(opened)
    assert bars[_GROUP + ".bar_0"]["linewidth"] > 0
    assert bars[_GROUP + ".bar_1"]["linewidth"] == 0
    assert bars[_GROUP + ".bar_2"]["linewidth"] > 0
    edit = [
        dict(object=_GROUP, prop="linewidth", value=2),
        dict(object=_GROUP, prop="edgecolor", value="#867915"),
    ]
    bad = tmp_path / "bad.json"
    result = chartdoc.edit(tmp_path / "a.json", edit, bad)
    assert result["ok"] and [r["reason"] for r in result["records"]] == ["r_zero_bar_edge"] * 2
    assert chartdoc.copy_status(result["copy"]["seq"], wait=120)["state"] == "refused"
    out = tmp_path / "bad.R"
    assert not chartdoc.write_copy(bad, out)["ok"]
    assert not out.exists() and source.read_bytes() == original
