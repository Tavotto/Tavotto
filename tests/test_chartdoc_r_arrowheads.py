"""A physical-size head belongs to its editable line, including on flipped scales."""

import pytest

from tavotto import chartdoc
from tests.test_chartdoc_r import _ok, _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_lines import _edit, _plot
from tests.test_chartdoc_r_multilayer import _round_trip
from tests.test_chartdoc_r_statistics import _DATA


def test_each_complete_segment_keeps_its_row_and_arrow(tmp_path):
    source = _plot(tmp_path, _DATA + "geom_segment(aes(xend=x+1,yend=y),arrow=grid::arrow())")
    opened, _ = _round_trip(
        source,
        [_edit(2, "color", "#125596"), _edit(3, "linewidth", 2.5)],
        """
d <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(d$colour[4] == "#125596", d$colour[3] != d$colour[4])
""",
    )
    model = opened["chart"]["model"]
    assert len(model["series"]) == 5
    for series, x in zip(model["series"], [1, 2, 4, 5, 6], strict=True):
        assert model["dataset"]["columns"][series["x"]] == [x, x + 1]
        spec = series["segment_heads"]
        assert spec["ends"] == "last" and spec["type"] == "open"
        assert spec["head_pt"] == pytest.approx([18, 9 * 3**0.5])


@pytest.mark.parametrize(
    "coords,angle,options,extra",
    [
        ("x=1,y=1,xend=1,yend=1", "ends='last'", "", ""),
        (
            "x=2,y=2,xend=2.02,yend=2.01",
            "type='closed',ends='both',length=grid::unit(6,'mm')",
            ",alpha=.32,linewidth=1.25",
            "",
        ),
        (
            "x=1,y=3,xend=4,yend=1",
            "type='closed',ends='first',angle=35",
            ',arrow.fill="#AF4634",linejoin="mitre",lineend="square"',
            " + scale_x_log10() + scale_y_reverse() + coord_flip()",
        ),
        (
            "x=1,y=3,xend=4,yend=1",
            "ends='both',length=grid::unit(11,'pt')",
            ',lineend="round",linetype="dashed"',
            "",
        ),
    ],
    ids=["zero", "short-transparent", "log-reverse-flipped", "two-dashed"],
)
def test_annotation_heads_survive_the_standalone_copy(tmp_path, coords, angle, options, extra):
    source = _plot(
        tmp_path,
        "d <- data.frame(x=c(1,2,2,4),y=c(1,2,3,3))\np <- ggplot(d,aes(x,y)) + geom_point() + "
        + f'annotate("segment",{coords},colour="#1298C5",arrow=grid::arrow({angle}){options})'
        + extra,
    )
    opened, _ = _round_trip(source, [_edit(1, "color", "#A74922"), _edit(1, "linewidth", 2.3)])
    head = opened["chart"]["model"]["series"][1]["segment_heads"]
    if "arrow.fill" in options:
        assert head["fill"] == "#AF4634"
    if head["type"] == "closed":
        result = _ok(
            chartdoc.edit(tmp_path / "a.json", [_edit(1, "linestyle", "--")], tmp_path / "bad.json")
        )
        assert result["records"][0]["reason"] == "r_line_style"
        assert chartdoc.copy_status(result["copy"]["seq"], wait=120)["state"] == "refused"
