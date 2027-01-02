"""Match each original layer's key, painted order and independent copy in R."""

from xml.etree import ElementTree as ET

import pytest

from tavotto import chartdoc, chartdoc_r
from tavotto.rchart import svg
from tests.test_chartdoc_r import _ok, _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_lines import _edit, _plot
from tests.test_chartdoc_r_multilayer import _round_trip
from tests.test_chartdoc_r_statistics import _DATA, _fill

_GROUPS = """
x <- rep(1:8,3)
g <- rep(c("first","second","third"),each=8)
y <- x+c(1,4,1,3,0,2,3,-1)+rep(c(1,4,7),each=8)
d <- data.frame(x,y,v=y+c(.6,1,0,.2),g)
p <- ggplot(d,"""
_BELOW = ' + theme(legend.position="bottom")'
_RIBBON = "aes(x,y,colour=g,fill=g)) + geom_ribbon(aes(ymin=y-1,ymax=y+.5),alpha=.3) + geom_line()"


@pytest.mark.parametrize(
    "layers,edits",
    [
        ("aes(x,y,fill=g)) + geom_area()", [_fill(0, "facecolor", "#145599")]),
        (
            'aes(x,y,fill=g)) + geom_area(position="identity",alpha=.4)' + _BELOW,
            [_fill(1, "alpha", 0.7)],
        ),
        (
            "aes(v,fill=g)) + geom_density(alpha=.5,n=32)",
            [_fill(0, "facecolor", "#674589"), _edit(1, "color", "#136643")],
        ),
        (
            'aes(v,fill=g)) + geom_density(position="identity",alpha=.3,n=32)' + _BELOW,
            [_edit(1, "linewidth", 2.2), _fill(2, "alpha", 0.6)],
        ),
        (
            _RIBBON,
            [
                _fill(0, "facecolor", "#234985"),
                _edit(1, "color", "#134517"),
                _edit(4, "linewidth", 2),
            ],
        ),
        (
            _RIBBON + ' + guides(fill="none",colour="none")',
            [_fill(1, "facecolor", "#338544"), _edit(3, "color", "#573311")],
        ),
        ("aes(v,colour=g)) + geom_density(n=32)", [_edit(2, "color", "#134512")]),
        (
            "aes(v,colour=g)) + geom_density(n=32,alpha=.5)" + _BELOW,
            [_fill(1, "facecolor", "#879423"), _edit(0, "visible", False)],
        ),
    ],
    ids=["area", "identity", "density", "bottom", "ribbon", "hidden", "hollow", "only-edge"],
)
def test_three_groups_follow_the_independent_brush_and_outline(tmp_path, layers, edits):
    source = _plot(tmp_path, _GROUPS + layers)
    opened, _ = _round_trip(source, edits)
    guides = opened["chart"]["binding"].get("legend", [])
    if "guides(" in layers:
        assert not guides
        return
    (guide,) = guides
    assert [e["label"] for e in guide["entries"]] == ["first", "second", "third"]
    if "geom_area(" not in layers:
        for i, entry in enumerate(guide["entries"]):
            assert entry["sample"] == "series_style"
            assert entry["series"] == f"g{2 * i + 1}" and entry["overlay"][0] == f"g{2 * i + 2}"


@pytest.mark.parametrize("points_first", [True, False])
def test_fit_preserves_order_of_point_brush_and_line(tmp_path, points_first):
    fit = 'geom_smooth(method="lm",n=16)'
    geoms = "geom_point() + " + fit if points_first else fit + " + geom_point()" + _BELOW
    source = _plot(tmp_path, _GROUPS + "aes(x,y,colour=g)) + " + geoms)
    edits = [_fill(1, "alpha", 0.7), _edit(5 if points_first else 2, "color", "#662134")]
    if not points_first:
        edits.extend([_edit(1, "visible", False), _fill(2, "visible", False)])
    opened, _ = _round_trip(source, edits)
    guide = opened["chart"]["binding"]["legend"][0]
    entry = guide["entries"][0]
    order = ["g1", "l2_g1", "l2_g2"] if points_first else ["g1", "g2", "l2_g1"]
    assert [entry["series"], *entry["overlay"]] == order
    if not points_first:
        return
    # Alter only the key, leaving every data mark and colour untouched.
    path = tmp_path / "redrawn.svg"
    original = chartdoc_r.display(path.read_text("utf-8"), keep_covered=True)
    for fault in ("order", "missing", "extra"):
        root = ET.parse(path).getroot()
        group, point = next(
            (g, i)
            for g in root.iter()
            for i, node in enumerate(g[:-2])
            if node.tag == svg._SVG + "circle"
            and g[i + 1].tag == svg._SVG + "rect"
            and "#999999" in g[i + 1].get("style", "")
            and g[i + 2].tag == svg._SVG + "line"
        )
        if fault == "order":
            group[point], group[point + 1] = group[point + 1], group[point]
        elif fault == "missing":
            del group[point + 2]
        else:
            group.insert(point + 2, group[point + 2])
        changed = chartdoc_r.display(ET.tostring(root, encoding="unicode"), keep_covered=True)
        wrong = chartdoc_r._compare(original, changed)
        code = {"order": "paint_order", "missing": "marks_missing", "extra": "marks_extra"}[fault]
        assert code in {d["code"] for d in wrong}


@pytest.mark.parametrize("grouped", [False, True])
def test_histogram_and_density_keep_both_statistics(tmp_path, grouped):
    if grouped:
        layers = (
            "aes(v,fill=g)) + geom_histogram(aes(y=after_stat(density)),bins=6,"
            'position="identity",alpha=.4) + geom_density(n=32,alpha=.5)' + _BELOW
        )
    else:
        layers = "aes(v)) + geom_histogram(aes(y=after_stat(density)),bins=6) + geom_density(n=32)"
    source = _plot(tmp_path, _GROUPS + layers)
    opened, _ = _round_trip(
        source,
        [
            dict(object="axes_0.barseries_0", prop="facecolor", value="#654312"),
            _edit(0, "color", "#453982"),
        ],
        """
d <- ggplot_build(printed[[1]])$data
stopifnot(nrow(d[[1]]) %% 6 == 0, nrow(d[[2]]) %% 32 == 0)
stopifnot(d[[1]]$fill[1]=="#654312", d[[2]]$colour[1]=="#453982")
""",
    )
    assert [s["kind"] for s in opened["chart"]["model"]["series"]].count("bar") == (
        3 if grouped else 1
    )


@pytest.mark.parametrize(
    "change,side,bar,brush",
    [
        (
            dict(object="axes_0.barseries_0", prop="facecolor", value="#654312"),
            "top",
            "#654312",
            "#9374B5",
        ),
        (_fill(0, "facecolor", "#346654"), "bottom", "#9374B5", "#346654"),
        (_edit(0, "linewidth", 2.2), "top", "#9374B5", "#9374B5"),
    ],
    ids=["bar", "density", "width"],
)
def test_hollow_density_keeps_its_own_merged_key_fill(tmp_path, change, side, bar, brush):
    source = _plot(
        tmp_path,
        _GROUPS
        + """
aes(v,fill=g)) +
geom_histogram(aes(y=after_stat(density)),bins=6,position="identity",alpha=.4) +
geom_density(aes(x=v,colour=g),inherit.aes=FALSE,n=32,alpha=.5) +
scale_fill_manual(values=c("#9374B5","#38B773","#D43147"),guide=guide_legend(reverse=TRUE)) +
scale_colour_manual(values=c("#311D4F","#247358","#940F2B"),guide=guide_legend(reverse=TRUE))
"""
        + f'p <- p + theme(legend.position="{side}")',
    )
    painted = change["object"] == "axes_0.fill_0"
    check = 'all(d$fill=="#346654")' if painted else "all(is.na(d$fill))"
    opened, _ = _round_trip(
        source,
        [change],
        f"""
b <- ggplot_build(printed[[1]])
d <- subset(b$data[[2]],group==1)
stopifnot(nrow(d)==32, {check}, all(d$colour=="#311D4F"))
gt <- ggplotGrob(printed[[1]])
legend <- gt$grobs[[which(gt$layout$name=="guide-box-{side}")]]$grobs[[1]]
key <- legend$grobs[grepl("^key-",legend$layout$name)][[3]]
inks <- tail(vapply(key$children,function(x) substr(x$gp$fill,1,7),""),2)
stopifnot(identical(unname(inks),c("{bar}","{brush}")))
""",
    )
    entry = opened["chart"]["binding"]["legend"][0]["entries"][2]
    assert entry["label"] == "first" and entry["sample_style"] == dict(facecolor="#9374B5")
    assert entry["overlay"] == ["l2_g1", "l2_g2"]

    def fills(name):
        root = ET.parse(tmp_path / f"{name}.svg").getroot()
        return [
            svg._fill(
                root.find(f".//*[@id='grid_legend_0.sample_2{suffix}']//{svg._SVG}path"), "NONE"
            )
            for suffix in ("", "_1")
        ]

    assert fills("a") == fills("undo-0") == ["#9374B5", "#9374B5"]
    assert fills("b") == fills("c") == [bar, brush]


def test_unrepresentable_key_is_an_adapter_refusal(tmp_path):
    layers = 'aes(x,y,colour=g)) + geom_point() + geom_smooth(method="lm",n=16) + geom_line()'
    folder = tmp_path / "input"
    folder.mkdir()
    source = _plot(folder, _GROUPS + layers)
    original = source.read_bytes()
    result = chartdoc.open_source(source, folder / "chart.json")
    assert not result["ok"] and result["code"] == "r_legend_unrecognised"
    assert source.read_bytes() == original and list(folder.iterdir()) == [source]


@pytest.mark.parametrize(
    "layers,edges",
    [
        ('annotate("rect", xmin=2,xmax=4,ymin=-Inf,ymax=Inf) + geom_line()', ["ymin", "ymax"]),
        ('annotate("rect", xmin=-Inf,xmax=4,ymin=-2,ymax=3)', ["xmin"]),
        (
            'annotate("rect",xmin=-Inf,xmax=5,ymin=-Inf,ymax=Inf,colour="red",alpha=.4)'
            " + geom_point() + coord_flip() + scale_x_reverse()",
            ["xmin", "xmax", "ymin"],
        ),
        (
            'annotate("rect",xmin=2,xmax=Inf,ymin=1,ymax=Inf,colour="red",alpha=.35)'
            " + geom_point() + scale_x_log10()",
            ["xmax", "ymax"],
        ),
    ],
    ids=["both", "one", "flipped-reverse", "corner-log"],
)
def test_annotation_ends_follow_the_live_axis_limits(tmp_path, layers, edges):
    source = _plot(tmp_path, _DATA + layers)
    edits = [_fill(0, "facecolor", "#157943")]
    if edges[0] == "ymin" or len(edges) == 3:
        edits.append(_fill(0, "alpha", 0.6))
    opened, _ = _round_trip(
        source,
        edits,
        """box <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(box$fill == "#157943", any(is.infinite(unlist(box[c("xmin","xmax","ymin","ymax")]))))""",
    )
    model = opened["chart"]["model"]
    panel = model["axes"][0]
    box = model["series"][0]
    assert box["region"] == dict(shape="panel_span", panel_edges=edges)
    columns = model["dataset"]["columns"]
    assert len(columns[box["x"]]) + len(columns[box["y"]]) == 4 - len(edges)
    changes = []
    for dim in "xy":
        lo, hi = panel[dim + "lim"]
        pad = (hi - lo) / 2
        lower = lo / 2 if panel[dim + "scale"] == "log" else lo - pad
        # The model stores an increasing range and an independent direction.
        # Axis edits use the displayed endpoint order, including on a flipped scale.
        limits = [lower, hi + pad]
        if panel.get("invert_" + dim):
            limits.reverse()
        changes.append(dict(object="axes_0", prop=dim + "lim", value=limits))
    result = _ok(chartdoc.edit(tmp_path / "a.json", changes, tmp_path / "zoom.json"))
    assert chartdoc.copy_status(result["copy"]["seq"], wait=120)["state"] == "refused"
    _ok(chartdoc.render(tmp_path / "zoom.json", tmp_path / "zoom.svg"))
    root = ET.parse(tmp_path / "zoom.svg").getroot()
    # An outlined collection may define its path once and place it by <use>.
    owner = set(root.find(".//*[@id='axes_0.fill_0']").iter())
    (path,) = [
        shape
        for node, shape in svg._items(root)
        if node in owner and shape.tag == svg._SVG + "path"
    ]
    x, y, width, height = panel["rect"]
    limits = dict(xmin=x, xmax=x + width, ymin=y + height, ymax=y)
    for dim in "xy":
        if panel.get("invert_" + dim):
            a, b = dim + "min", dim + "max"
            limits[a], limits[b] = limits[b], limits[a]
    points = svg._numbers(path.get("d"))
    for edge in edges:
        assert min(abs(v - limits[edge]) for v in points["xy".index(edge[0]) :: 2]) < 0.5
