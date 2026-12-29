"""R line and scatter documents, verified against the copy's own ggplot object."""

import json

from tavotto import chartdoc
from tests.test_chartdoc_r import _renderer as _renderer, pytestmark as pytestmark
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
