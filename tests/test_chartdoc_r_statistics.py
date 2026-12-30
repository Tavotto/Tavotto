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
        ("geom_segment(aes(xend=x+1,yend=y),arrow=grid::arrow())", "r_line_style"),
        ('annotate("text", x=2,y=3,label="A") + geom_point()', "r_layer_count"),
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
