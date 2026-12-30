"""Zoom into real ggplot layers without dropping source rows at the page boundary."""

import pytest

from tests.test_chartdoc_r import _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_lines import _edit, _plot, _strokes, _value
from tests.test_chartdoc_r_multilayer import _round_trip
from tests.test_chartdoc_r_row_order import _legend_labels


def test_zoomed_lines_and_interleaved_points_write_whole_groups_including_offpage_rows(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=c(-9,-6,2,2,7,7,9,8), y=c(16,-5,4,4,6,6,-7,23),
                arm=c("A","B","B","A","A","B","A","B"))
p <- ggplot(d, aes(x,y,colour=arm)) +
  geom_line(linewidth=.7, linetype="dashed") + geom_point(size=2.5) +
  scale_colour_manual(values=c(A="#CA5420", B="#273654")) +
  coord_cartesian(xlim=c(0,10), ylim=c(0,10), expand=FALSE)
""",
    )
    opened, records = _round_trip(
        source,
        [_edit(0, "linestyle", ":"), _edit(2, "color", "#314159"), _edit(2, "markersize", 11)],
        """
layers <- ggplot_build(printed[[1]])$data
stopifnot(all(layers[[1]]$linetype[layers[[1]]$group==1] == "13"))
pts <- layers[[2]]
arm <- c(1,4,5,7)
stopifnot(identical(pts$x, c(-9,-6,2,2,7,7,9,8)))
stopifnot(identical(pts$y, c(16,-5,4,4,6,6,-7,23)))
stopifnot(all(pts$colour[arm] == "#314159"), all(pts$colour[-arm] == "#273654"))
stopifnot(length(unique(pts$size[arm]))==1L, all(pts$size[arm]>2.5), all(pts$size[-arm]==2.5))
""",
    )
    assert all(r["writable"] for r in records)
    assert opened["chart"]["model"]["series"][2]["row_order"]["rows"] == [0, 3, 4, 6]
    assert _value(tmp_path / "c.json", 2, "markersize") == 11
    for name in ("a.svg", "b.svg", "c.svg"):
        assert _legend_labels((tmp_path / name).read_bytes()) == ["A", "B"]


def test_zoomed_dashed_path_keeps_its_turns_and_restarts_only_at_missing_data(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=c(-8,2,14,6,NA,12,8,3,-7), y=c(1,3,5,8,NA,2,3,7,12))
p <- ggplot(d, aes(x,y,group=1)) +
  geom_path(colour="#238451", alpha=.7, linetype="dashed", na.rm=TRUE) +
  coord_cartesian(xlim=c(0,10), ylim=c(0,10), expand=FALSE)
""",
    )
    _, records = _round_trip(
        source,
        [_edit(0, "linewidth", 2.4)],
        """
z <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(identical(z$x,c(-8,2,14,6,NA,12,8,3,-7)), is.na(z$y[5]), all(z$alpha==.7))
""",
    )
    assert records[0]["writable"]
    for name in ("a.svg", "b.svg", "c.svg"):
        assert [p.count("L") for p in _strokes(tmp_path / name, "#238451")] == [3, 3]


@pytest.mark.parametrize("direction", ["hv", "vh"])
def test_zoomed_steps_keep_both_ends_of_each_tread(tmp_path, direction):
    source = _plot(
        tmp_path,
        f"""
d <- data.frame(t=c(-9,2,6,9,13), z=c(3,-7,4,15,5))
p <- ggplot(d, aes(t,z)) +
  geom_step(direction="{direction}", colour="#234567", linetype="dashed") +
  coord_cartesian(xlim=c(0,10), ylim=c(0,10), expand=FALSE)
""",
    )
    _, records = _round_trip(
        source,
        [_edit(0, "color", "#123443")],
        """
z <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(identical(z$x, c(-9,2,6,9,13)), all(z$colour=="#123443"))
""",
    )
    assert records[0]["geometry"] == "steps"
    assert _value(tmp_path / "c.json", 0, "color").upper() == "#123443"
