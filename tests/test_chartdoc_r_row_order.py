"""Real R point layers keep group identity while rows interleave on the page."""

import copy
import json
import re
import xml.etree.ElementTree as ET

import pytest

from tavotto import chartdoc, chartdoc_r
from tavotto.rchart import layers, legend
from tests.test_chartdoc_r import _ok, _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_lines import _edit, _plot, _value
from tests.test_chartdoc_r_multilayer import _round_trip


def _groups(svg):
    return [
        gid
        for node in ET.fromstring(svg).iter()
        if (gid := node.get("id", "")).startswith("axes_0.lines_")
    ]


def _series_order(document):
    return [s.get("row_order") for s in document["chart"]["model"]["series"]]


def _legend_labels(svg):
    return [
        "".join(node.itertext()).strip()
        for node in ET.fromstring(svg).iter()
        if re.fullmatch(r"axes_0\.legend\.texts_[0-9]+", node.get("id", ""))
    ]


@pytest.mark.parametrize(
    "x,y,groups,mapping,alpha,surround",
    [
        ("1,3,1.02,5", "1,3,1.01,5", ("b", "a"), "colour", 1, False),
        ("1,3,1,5,1,4", "1,3,1,5,1,4", ("c", "a", "b"), "colour", 0.4, False),
        ("1,3,1,5", "1,3,1,5", ("b", "a"), "shape", 0.6, False),
        ("1,3,1.02,5", "1,3,1.01,5", ("b", "a"), "colour", 0.6, True),
    ],
)
def test_whole_point_groups_keep_their_draw_and_hit_order(
    tmp_path, x, y, groups, mapping, alpha, surround
):
    points = f"geom_point(aes({mapping}=g), size=4, alpha={alpha})"
    if surround:
        points = f"geom_line(aes(y=3,group=1)) + {points} + geom_line(aes(y=2,group=1))"
    source = _plot(
        tmp_path,
        f"""
d <- data.frame(x=c({x}), y=c({y}), g=rep(c({",".join(map(repr, groups))}), each=2))
p <- ggplot(d, aes(x,y)) + {points}
""",
    )
    start = int(surround)
    # The last group in the worksheet is on top, independent of the key order.
    indices = [start + sorted(groups).index(group) for group in groups]
    top = indices[-1]
    opened, records = _round_trip(
        source,
        [_edit(top, "color", "#6375AB")],
        f"""
d <- ggplot_build(printed[[1]])$data[[{start + 1}]]
stopifnot(identical(d$x, c({x})), identical(d$y, c({y})))
stopifnot(all(tail(d$colour, 2) == "#6375AB"), all(d$alpha == {alpha}))
""",
    )
    assert records[0]["writable"]
    assert _series_order(opened)[top]["rows"] == [len(groups) * 2 - 2, len(groups) * 2 - 1]
    order = [0, *indices, len(groups) + 1] if surround else indices
    for name in ("a", "b", "c"):
        path = tmp_path / f"{name}.json"
        svg, result = chartdoc._checked(json.loads(path.read_bytes()))
        assert _groups(svg) == [f"axes_0.lines_{i}" for i in order]
        targets = {
            item["gid"]: item["geometry"]
            for item in result["manifest"]["elements"]
            if item["gid"].startswith("axes_0.lines_")
        }
        hits = [targets[f"axes_0.lines_{i}"]["paint_order"] for i in indices]
        assert hits == sorted(set(hits))


def test_common_start_keeps_b_before_a_even_when_the_legend_sorts_a_first(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=c(1,2,1,2), y=c(3,5,3,4), g=c("B","B","A","A"))
p <- ggplot(d, aes(x,y,colour=g)) + geom_line() + geom_point()
""",
    )
    _, records = _round_trip(
        source,
        [_edit(1, "linestyle", "--"), _edit(3, "marker", "D")],
        """
layers <- ggplot_build(printed[[1]])$data
stopifnot(all(layers[[1]]$linetype[layers[[1]]$group==2] == "44"))
stopifnot(all(layers[[2]]$shape == c(23,23,19,19)))
""",
    )
    assert all(record["writable"] for record in records)
    for name in ("a.svg", "b.svg", "c.svg"):
        drawing = (tmp_path / name).read_bytes()
        assert _legend_labels(drawing) == ["A", "B"]
        # The two lines remain underneath both dots. Only the point layer
        # follows the worksheet rows, with A on top at the shared start.
        assert _groups(drawing) == [f"axes_0.lines_{i}" for i in (0, 1, 3, 2)]


def test_opposite_stacks_at_two_sites_still_have_two_editable_groups(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=c(1,1,2,2), y=c(3,3,5,5), g=c("A","B","B","A"))
p <- ggplot(d, aes(x,y,colour=g)) + geom_point(size=5) +
     scale_colour_manual(values=c(A="#CF4828", B="#246CB5"))
""",
    )
    opened, records = _round_trip(
        source,
        [_edit(0, "color", "#314159"), _edit(1, "markersize", 12), _edit(1, "marker", "D")],
        """
points <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(identical(points$x, c(1,1,2,2)), identical(points$y, c(3,3,5,5)))
stopifnot(all(points$colour == c("#314159","#246CB5","#246CB5","#314159")))
stopifnot(all(points$shape == c(19,23,23,19)))
""",
    )
    assert all(r["writable"] and r["geometry"] == "points" for r in records)
    a, b = "axes_0.lines_0", "axes_0.lines_1"
    for name in ("a", "b", "c"):
        path = tmp_path / f"{name}.json"
        assert _series_order(json.loads(path.read_bytes())) == [
            dict(group="g1", rows=[0, 3]),
            dict(group="g1", rows=[1, 2]),
        ]
        assert _groups(path.with_suffix(".svg").read_bytes()) == [a, b, a + ".symbols_1"]
        first, second = chartdoc.objects(path)
        assert first["id"] == first["svg_id"] == a and second["id"] == second["svg_id"] == b
        assert first["svg_ids"] == [a, a + ".symbols_1"]
        assert first["legend_svg_ids"] and second["legend_svg_ids"]
        assert set(first["legend_svg_ids"]).isdisjoint(second["legend_svg_ids"])
    assert _value(tmp_path / "c.json", 1, "markersize") == 12

    # Explicitly redraw by series. Each group's points are still correct,
    # but the second site's top colour is wrong and must remain a refusal.
    _, found = chartdoc_r.draft(source)
    legacy = copy.deepcopy(opened)
    for series in legacy["chart"]["model"]["series"]:
        del series["row_order"]
    grouped = chartdoc._checked(legacy)[0].decode()
    assert [e["code"] for e in chartdoc_r.verify(found, grouped)] == ["paint_order"]
    wrong_owner = (
        (tmp_path / "a.svg").read_text(encoding="utf-8").replace(a + ".symbols_1", b + ".symbols_1")
    )
    assert layers.verify(found, wrong_owner, legend.left_edge(found)) == [{"code": "layer_order"}]


@pytest.mark.parametrize("points_first", [False, True])
def test_translucent_points_interleave_only_within_their_own_layer(tmp_path, points_first):
    geoms = ["geom_line(linewidth=.8)", "geom_point(size=5, alpha=.6)"]
    if points_first:
        geoms.reverse()
    source = _plot(
        tmp_path,
        f"""
d <- data.frame(x=c(1,1,2,2), y=c(3,3,5,4), g=c("B","A","B","A"))
p <- ggplot(d,aes(x,y,colour=g)) + {" + ".join(geoms)} +
     scale_colour_manual(values=c(A="#CF4828", B="#246CB5"))
""",
    )
    point, line = (0, 2) if points_first else (2, 0)
    opened, records = _round_trip(
        source,
        [_edit(line, "linestyle", "--"), _edit(point, "marker", "D")],
        f"""
layers <- ggplot_build(printed[[1]])$data
lines <- layers[[{line // 2 + 1}]]
points <- layers[[{point // 2 + 1}]]
stopifnot(all(lines$linetype[lines$group==1] == "44"))
stopifnot(all(points$shape == c(19,23,19,23)), all(points$alpha == .6))
""",
    )
    assert [r["geometry"] for r in records] == ["lines", "points"]
    group = "g1" if points_first else "l2_g1"
    order = _series_order(opened)
    assert order[line : line + 2] == [None, None]
    assert order[point : point + 2] == [
        dict(group=group, rows=[1, 3]),
        dict(group=group, rows=[0, 2]),
    ]
    keys = opened["chart"]["binding"]["legend"][0]["entries"]
    assert [(e["series"], e["overlay"]) for e in keys] == [("g1", ["l2_g1"]), ("g2", ["l2_g2"])]
    a, b = (f"axes_0.lines_{i}" for i in (point, point + 1))
    points = [b, a, b + ".symbols_1", a + ".symbols_1"]
    lines = [f"axes_0.lines_{i}" for i in (line, line + 1)]
    for name in ("a.svg", "b.svg", "c.svg"):
        drawing = (tmp_path / name).read_bytes()
        assert _legend_labels(drawing) == ["A", "B"]
        assert _groups(drawing) == (points + lines if points_first else lines + points)


def test_disjoint_groups_use_the_original_svg_until_an_edit_creates_an_overlap(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=c(0,1,1.08,2), y=c(0,1,1,2), g=c("A","B","A","B"))
p <- ggplot(d, aes(x,y,colour=g)) + geom_point(size=1.5, show.legend=FALSE)
""",
    )
    opened, _ = _round_trip(source, [_edit(0, "markersize", 24)])
    a, b = "axes_0.lines_0", "axes_0.lines_1"
    original = (tmp_path / "a.svg").read_bytes()
    assert _groups(original) == [a, b]
    for series in opened["chart"]["model"]["series"]:
        del series["row_order"]
    assert chartdoc._checked(opened)[0] == original
    for name in ("b.svg", "c.svg"):
        assert _groups((tmp_path / name).read_bytes()) == [a, b, a + ".symbols_1", b + ".symbols_1"]


def test_hiding_one_of_three_groups_removes_all_of_its_runs(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=c(0,0,0,1,1,1), y=c(1,1,1,2,2,2), g=c("C","A","B","A","C","B"))
p <- ggplot(d, aes(x,y,colour=g)) + geom_point(size=4, alpha=.5)
""",
    )
    path = tmp_path / "points.json"
    _ok(chartdoc.open_source(source, path))
    document = json.loads(path.read_bytes())
    a, b, c = (f"axes_0.lines_{i}" for i in range(3))
    assert _series_order(document) == [
        dict(group="g1", rows=[1, 3]),
        dict(group="g1", rows=[2, 5]),
        dict(group="g1", rows=[0, 4]),
    ]
    before, _ = chartdoc._checked(document)
    assert _groups(before) == [
        c,
        a,
        b,
        a + ".symbols_1",
        c + ".symbols_1",
        b + ".symbols_1",
    ]
    document["overrides"].append(dict(gid=b, prop="visible", value=False))
    hidden, _ = chartdoc._checked(document)
    # A single empty target remains so that showing the series again is possible.
    (placeholder,) = ET.fromstring(hidden).findall(f".//*[@id='{b}']")
    assert placeholder.get("display") == "none" and len(placeholder) == 0
    assert [gid for gid in _groups(hidden) if gid != b] == [c, a, c + ".symbols_1"]
    for drawing in (before, hidden):
        assert _legend_labels(drawing) == ["A", "B", "C"]
    document["overrides"].pop()
    assert chartdoc._checked(document)[0] == before


def test_each_point_layer_keeps_both_strokes_per_marker_after_na_removal(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=c(0,0,1,1,1,2,2), y=c(0,0,1,NA,1,2,2), g=c("B","A","B","A","A","B","A"),
    ink=c("#314159","#CF4828","#314159","#CF4828","#115566","#314159","#CF4828"))
p <- ggplot(d, aes(x,y,group=g,colour=I(ink))) +
     geom_point(shape=3, size=4, stroke=.85, alpha=.6) +
     geom_point(shape=4, size=3, stroke=.85, alpha=.6)
""",
    )
    path = tmp_path / "crosses.json"
    _ok(chartdoc.open_source(source, path))
    document = json.loads(path.read_bytes())
    order = _series_order(document)
    svg, _ = chartdoc._checked(document)
    runs = _groups(svg)
    root = ET.fromstring(svg)
    assert len(runs) == 12 and len(order) == 8
    # A's colours form three runs. The same B object crosses all three.
    for i, group in enumerate(("g1", "l2_g1")):
        assert order[4 * i : 4 * i + 4] == [
            dict(group=group, rows=rows) for rows in ([1], [3], [5], [0, 2, 4])
        ]
        first, second, third, b = (f"axes_0.lines_{4 * i + n}" for n in range(4))
        assert runs[6 * i : 6 * i + 6] == [
            b,
            first,
            b + ".symbols_1",
            second,
            b + ".symbols_2",
            third,
        ]
    for gid in runs:
        strokes = root.findall(f".//*[@id='{gid}']//{{*}}path")
        assert [p.get("d").count("L") for p in strokes] == [1, 1]
