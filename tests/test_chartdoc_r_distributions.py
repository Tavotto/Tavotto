"""Whole fitted distributions, captured jitter positions and standalone R copies."""

import json
import subprocess

import pytest

from tavotto import chartdoc, chartdoc_r
from tavotto.engine import rlocate
from tests.test_chartdoc_r import _ok, _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_lines import _edit, _plot
from tests.test_chartdoc_r_multilayer import _round_trip, _run_copy

_ROWS = """
d <- data.frame(trial=rep(c("A","B"), c(7,8)), v=c(1,2,4,4,5,6,22,1,1,2,4,5,6,8,NA))
p <- ggplot(d,aes(trial,v)) +
"""


def _brush(i, prop, value):
    return dict(object=f"axes_0.fill_{i}", prop=prop, value=value)


def _continue(source, stem, changes, *, measure_labels=False):
    """Edit the standalone copy once again and compare with a fresh R process."""
    folder = source.parent
    original = source.read_bytes()
    edited, script, reopened = [folder / (stem + ext) for ext in (".json", ".R", "-open.json")]
    result = _ok(chartdoc.edit(source, changes, edited))
    assert chartdoc.copy_status(result["copy"]["seq"], wait=120)["state"] == "ok"
    _ok(chartdoc.write_copy(edited, script))
    independent = _run_copy(folder, script, measure_labels=measure_labels)
    _ok(chartdoc.open_source(script, reopened))
    for name in edited, reopened:
        path = name.with_suffix(".svg")
        _ok(chartdoc.render(name, path))
        assert not chartdoc_r.picture_differs(independent, path.read_bytes())
    assert source.read_bytes() == original
    return edited, reopened


def test_boxes_are_whole_objects_with_the_original_five_numbers_and_outliers(tmp_path):
    source = _plot(
        tmp_path, _ROWS + 'geom_boxplot(staplewidth=.5,fill="tan",alpha=.4,colour="blue")'
    )
    opened, edits = _round_trip(
        source,
        [
            _brush(0, "facecolor", "#81BAA9"),
            _brush(0, "edgecolor", "#20453F"),
            _brush(0, "linewidth", 2.3),
        ],
        """
d <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(identical(d$fill,c("#81BAA9","tan")), identical(d$colour,c("#20453F","blue")))
stopifnot(abs(d$linewidth[1]*ggplot2::.pt*.75-2.3)<1e-8, d$linewidth[2]==.5)
stopifnot(identical(d$outliers[[1]],22), d$middle[1]==4,d$upper[1]==5.5)
""",
    )
    assert {record["object"] for record in edits} == {"axes_0.fill_0"}
    model = opened["chart"]["model"]
    first, second = model["series"]
    assert [o["id"] for o in chartdoc.objects(tmp_path / "a.json")] == [
        "axes_0.fill_0",
        "axes_0.fill_1",
    ]
    columns = model["dataset"]["columns"]
    assert columns[first["y"]] == [1, 3, 4, 5.5, 6]
    assert columns[second["y"]] == [1, 1.5, 4, 5.5, 8]
    spec = first["quartile_box"]
    assert spec["part"] == "summary" and spec["cap_width"] == spec["width"] / 2
    assert "color" not in spec["outliers"]
    assert columns[spec["outliers"]["column"]] == [22]
    assert "marker" not in spec["outliers"]


@pytest.mark.parametrize("independent", [False, True])
def test_triangular_outliers_keep_their_source_size_and_ink(tmp_path, independent):
    extra = ',outlier.size=4,outlier.colour="tomato"' if independent else ""
    source = _plot(
        tmp_path,
        _ROWS
        + f'geom_boxplot(outlier.shape=17,colour="#245973"{extra})'
        + (" + coord_flip()" if independent else ""),
    )
    opened, _ = _round_trip(
        source,
        [_brush(0, "edgecolor", "#8C2728"), _brush(0, "linewidth", 1.7)],
        """
d <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(identical(d$outliers[[1]],22), identical(d$colour,c("#8C2728","#245973")))
stopifnot(abs(d$linewidth[1]*ggplot2::.pt*.75-1.7)<1e-8)
""",
    )
    for document in (opened, json.loads((tmp_path / "c.json").read_bytes())):
        first, second = document["chart"]["model"]["series"]
        assert "outliers" not in second["quartile_box"]
        dots = first["quartile_box"]["outliers"]
        assert dots["marker"]["shape"] == "^" and dots["marker"]["offset_y"] > 0
        assert dots["markeredgewidth"] == 0
        if independent:
            assert dots["color"] == "#FF6347" and dots["markersize"] > 8
        else:
            assert "color" not in dots and dots["markersize"] < 5


def test_box_and_outliers_reappear_with_the_saved_outline(tmp_path):
    source = _plot(tmp_path, _ROWS + "geom_boxplot(outlier.shape=17,staplewidth=.6)")
    _round_trip(
        source,
        [
            _brush(0, "visible", False),
            _brush(1, "visible", False),
            _brush(0, "edgecolor", "#237869"),
        ],
        """
d <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(identical(d$.tavotto_visible,c(FALSE,FALSE)), identical(d$outliers[[1]],22),
          d$colour[[1]]=="#237869")
""",
    )
    hidden = tmp_path / "c.json"
    fields = chartdoc.values(json.loads(hidden.read_bytes()))
    assert not fields["axes_0.fill_0"]["visible"] and not fields["axes_0.fill_1"]["visible"]
    _, restored = _continue(hidden, "restored", [_brush(0, "visible", True)])
    fields = chartdoc.values(json.loads(restored.read_bytes()))
    assert not fields["axes_0.fill_1"]["visible"]
    entry = fields["axes_0.fill_0"]
    assert entry["visible"] and entry["edgecolor"].upper() == "#237869"


@pytest.mark.parametrize("outlier", ['outlier.colour="purple"', "outlier.shape=NA"])
def test_variable_width_boxes_respect_custom_whiskers_and_distinct_outlier_ink(tmp_path, outlier):
    source = _plot(
        tmp_path,
        """
d <- data.frame(g=rep(c("A","B"),c(6,4)),v=c(1,1,2,3,4,9,2,3,3,4))
p <- ggplot(d,aes(g,v))+geom_boxplot(varwidth=TRUE,coef=.5,"""
        + outlier
        + ")",
    )
    opened, _ = _round_trip(
        source,
        [_brush(0, "edgecolor", "#1A5393")],
        """d <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(d$colour[1]=="#1A5393",d$xmax[1]-d$xmin[1]>d$xmax[2]-d$xmin[2])
""",
    )
    a, b = [s["quartile_box"] for s in opened["chart"]["model"]["series"]]
    assert a["width"] > b["width"]
    if "NA" in outlier:
        assert "outliers" not in a
    else:
        assert a["outliers"]["color"] == "#A020F0"


def test_degenerate_boxes_and_points_do_not_share_edits(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(k=c("A","B","B","C","C","C"),h=c(3,1,1,-1,0,1))
p <- ggplot(d,aes(k,h))+geom_boxplot(fill="blue")+geom_point(colour="tan")
""",
    )
    opened, edits = _round_trip(
        source,
        [_brush(1, "facecolor", "#C52623"), _edit(0, "color", "#246035")],
        """d <- ggplot_build(printed[[1]])$data
stopifnot(identical(d[[1]]$fill,c("blue","#C52623","blue")),all(d[[2]]$colour=="#246035"))""",
    )
    assert [e["layer"] for e in edits] == [1, 2]
    model = opened["chart"]["model"]
    assert [s["kind"] for s in model["series"]] == ["region"] * 3 + ["scatter"]
    assert model["dataset"]["columns"][model["series"][0]["y"]] == [3] * 5


def test_violins_use_every_fitted_vertex_and_have_one_editable_boundary(tmp_path):
    source = _plot(tmp_path, _ROWS + 'geom_violin(fill="#499EA5",alpha=.4,linewidth=.75)')
    opened, _ = _round_trip(
        source,
        [_brush(1, "facecolor", "#A66D21"), _brush(1, "edgecolor", "#7B2D15")],
        """d <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(all(d$colour[d$group==2]=="#7B2D15"), all(d$fill[d$group==2]=="#A66D21"))
stopifnot(all(d$fill[d$group==1]=="#499EA5"), all(d$alpha==.4))""",
    )
    model = opened["chart"]["model"]
    assert len(model["series"]) == 2
    for s in model["series"]:
        assert s["region"] == {"shape": "polygon"}
        heights = model["dataset"]["columns"][s["y"]]
        assert (
            len(heights) >= 1024
            and heights[: len(heights) // 2] == heights[len(heights) // 2 :][::-1]
        )


def test_explicit_violin_quantiles_follow_the_outline_and_rebuild(tmp_path):
    source = _plot(tmp_path, _ROWS + 'geom_violin(quantile.linetype="dashed")')
    opened, _ = _round_trip(source, [_brush(0, "edgecolor", "#684DAF"), _brush(1, "linewidth", 2)])
    series = opened["chart"]["model"]["series"]
    for item in series:
        strokes = item["region"]["interior_lines"]
        assert "color" not in strokes and "linewidth" not in strokes
        assert strokes["dashes"] == pytest.approx([16 / 3] * 2)
        assert len(strokes["paths"]) == 3


@pytest.mark.parametrize("flip", [False, True])
def test_quantiles_keep_turns_overprints_and_an_independent_pen(tmp_path, flip):
    groups = """
d <- data.frame(k=rep(c("A","B"), c(8,14)),
    y=c(-2,-2,-2,-2,1,2,3,4,-3,-3,1:5,1,1,1,2,2,2,2))
"""
    if flip:
        formula = "aes(k,y)"
        extra = " + coord_flip()"
    else:
        formula = "aes(y,k)"
        extra = ""
    source = _plot(
        tmp_path,
        groups
        + f"p <- ggplot(d,{formula}) + "
        + 'geom_violin(quantile.colour="#345598",quantile.linewidth=1.2,'
        + 'quantile.linetype="dotted",alpha=.45)'
        + extra,
    )
    opened, _ = _round_trip(source, [_brush(0, "linewidth", 3), _brush(1, "edgecolor", "#AD3321")])
    model = opened["chart"]["model"]
    first, second = [s["region"]["interior_lines"] for s in model["series"]]
    assert first["paths"][0][0] == first["paths"][0][-1] == 0
    assert len(first["paths"][0]) == 3
    columns = model["dataset"]["columns"]
    for dim in "xy":
        values = columns[model["series"][1][dim]]
        assert [values[i] for i in second["paths"][1]] == [values[i] for i in second["paths"][2]]
    assert first["color"] == second["color"] == "#345598"
    assert first["linewidth"] == pytest.approx(1.2 * 72.27 / 25.4 * 0.75)


@pytest.mark.parametrize(
    "layer,code",
    [
        ("geom_boxplot(notch=TRUE)", "r_box_notch"),
        (
            'geom_violin(quantile.linetype="solid",quantiles=seq(.01,.99,length.out=257))',
            "r_violin_quantiles",
        ),
    ],
)
def test_unknown_distribution_components_leave_no_output(tmp_path, layer, code):
    folder = tmp_path / "source"
    folder.mkdir()
    source = _plot(folder, _ROWS + layer)
    before = source.read_bytes()
    result = chartdoc.open_source(source, folder / "document.json")
    assert not result["ok"] and result["code"] == code
    assert list(folder.iterdir()) == [source] and source.read_bytes() == before


def _again(folder):
    actual = _run_copy(folder, folder / "copy.R")
    assert not chartdoc_r.picture_differs(actual, (folder / "b.svg").read_bytes())
    opened = json.loads((folder / "a.json").read_bytes())["chart"]["model"]
    copy = json.loads((folder / "c.json").read_bytes())["chart"]["model"]
    assert opened["dataset"] == copy["dataset"]
    for before, after in zip(opened["series"], copy["series"], strict=True):
        if "point_offsets" in before:
            for a, b in zip(before["point_offsets"], after["point_offsets"], strict=True):
                assert a == pytest.approx(b, abs=1e-12)


def test_unseeded_jitter_is_fixed_even_when_the_copy_runs_twice(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=1:4, y=c(1,5,-2,7), g=c("A","B","B","A"), ink=rep(c("red","blue"),2))
p <- ggplot(d,aes(x,y)) + geom_point(position="jitter")
""",
    )
    opened, _ = _round_trip(
        source,
        [_edit(0, "color", "#53834C")],
        """d <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(nrow(d)==4L,all(d$colour=="#53834C"))""",
    )
    _again(tmp_path)
    model = opened["chart"]["model"]
    (series,) = model["series"]
    assert model["dataset"]["columns"][series["x"]] == [1, 2, 3, 4]
    assert model["dataset"]["columns"][series["y"]] == [1, 5, -2, 7]
    assert len(series["point_offsets"]) == 4 and any(dx for dx, _ in series["point_offsets"])


def test_two_jitter_layers_draw_once_in_the_original_rng_stream(tmp_path):
    source = _plot(
        tmp_path,
        """
set.seed(123)
d <- data.frame(x=1:6,y=c(-1,2,1,NA,2,1))
p <- ggplot(d,aes(x,y)) + geom_jitter(width=.35,height=.15,colour="tan",na.rm=TRUE) +
    geom_point(position=position_jitter(width=.2,height=.3,seed=NULL),colour="blue",na.rm=TRUE)
""",
    )
    before = tmp_path / "direct.svg"
    subprocess.run(
        [
            rlocate.find_rscript(),
            "--vanilla",
            "-e",
            """library(ggplot2); a <- commandArgs(TRUE); svglite::svglite(a[2],width=5,height=4)
source(a[1],encoding="UTF-8"); invisible(dev.off())""",
            str(source),
            str(before),
        ],
        cwd=tmp_path,
        timeout=120,
        check=True,
        capture_output=True,
    )
    opened, _ = _round_trip(source, [_edit(1, "color", "#3485A3")])
    assert not chartdoc_r.picture_differs(
        chartdoc_r.display(before.read_text(encoding="utf-8")), (tmp_path / "a.svg").read_bytes()
    )
    first, second = opened["chart"]["model"]["series"]
    assert first["point_offsets"] != second["point_offsets"]
    assert first["point_offsets"][3][1] == second["point_offsets"][3][1] == 0
    _again(tmp_path)


def test_box_and_jitter_can_each_be_repainted(tmp_path):
    source = _plot(
        tmp_path,
        _ROWS + 'geom_boxplot(outlier.shape=NA)+geom_jitter(width=.18,height=0,colour="tan")',
    )
    opened, records = _round_trip(
        source,
        [_brush(0, "facecolor", "#583132"), _edit(0, "color", "#149599")],
        """d <- ggplot_build(printed[[1]])$data
stopifnot(d[[1]]$fill[1]=="#583132",all(d[[2]]$colour=="#149599"))""",
    )
    assert [e["layer"] for e in records] == [1, 2]
    point = opened["chart"]["model"]["series"][-1]
    assert all(dy == 0 and abs(dx) <= 0.18 for dx, dy in point["point_offsets"])
    _again(tmp_path)


@pytest.mark.parametrize("filled", [False, True])
def test_jittered_circles_keep_their_own_fill_and_box(tmp_path, filled):
    extra = ',fill="#D4C767",stroke=.9,alpha=.57,width=.1' if filled else ""
    source = _plot(
        tmp_path,
        "set.seed(344)\n" + _ROWS + f"geom_boxplot()+geom_jitter(shape=21{extra})",
    )
    changes = [_brush(1, "facecolor", "#1E3862"), _edit(0, "color", "#A04823")]
    opened, _ = _round_trip(
        source,
        changes,
        """
d <- ggplot_build(printed[[1]])$data
stopifnot(d[[1]]$fill[2]=="#1E3862",all(d[[2]]$shape==21),all(d[[2]]$colour=="#A04823"))
"""
        + (
            "stopifnot(all(d[[2]]$fill=='#D4C767'))"
            if filled
            else "stopifnot(all(is.na(d[[2]]$fill)))"
        ),
    )
    *boxes, points = opened["chart"]["model"]["series"]
    assert len(boxes) == 2
    assert points["style"]["markerfacecolor"] == ("#D4C767" if filled else "none")
    assert points["style"]["markeredgewidth"] > 0
    assert len(points["point_offsets"]) == 15
    _again(tmp_path)


@pytest.mark.parametrize("flip", [True, False])
def test_horizontal_boxes_keep_the_jitter_on_the_correct_axes(tmp_path, flip):
    mapping = "trial,v" if flip else "v,trial"
    width, height = (0.15, 0.04) if flip else (0.04, 0.15)
    source = _plot(
        tmp_path,
        "set.seed(351)\n"
        + _ROWS.replace("trial,v", mapping)
        + f'geom_boxplot(fill="tan")+geom_jitter(width={width},height={height},colour="blue")'
        + ("+coord_flip()" if flip else ""),
    )
    opened, _ = _round_trip(
        source,
        [_brush(0, "facecolor", "#E09865"), _edit(0, "color", "#206775")],
        """d <- ggplot_build(printed[[1]])$data
stopifnot(d[[1]]$fill[1]=="#E09865", all(d[[2]]$colour=="#206775"))""",
    )
    _again(tmp_path)
    first, second, scatter = opened["chart"]["model"]["series"]
    assert (
        first["quartile_box"]["orientation"]
        == second["quartile_box"]["orientation"]
        == "horizontal"
    )
    assert all(abs(dx) <= 0.04 and abs(dy) <= 0.15 for dx, dy in scatter["point_offsets"])
    assert scatter["point_offsets"][-1][0] == 0


@pytest.mark.parametrize(
    "formula,extra,seed",
    [("k,v", "", "seed=NULL,"), ("v,k", "", "seed=99L,"), ("k,v", " + coord_flip()", "")],
)
def test_dodged_jitter_preserves_positions_slots_and_rng(tmp_path, formula, extra, seed):
    source = tmp_path / "figure.R"
    source.write_text(
        f"""library(ggplot2)
set.seed(438L)
d <- data.frame(k=rep(c("East","West","South"),c(9,8,4)),
  a=c(rep(c("A","B"),8),"A",rep("B",4)),
  v=c(-3,-3,1,2,NA,1,2,2,8,-3,-3,-2,3,0,0,4,8,2,2,3,6))
p <- ggplot(d,aes({formula})) +
  geom_boxplot(aes(group=interaction(k,a)),position=position_dodge(width=.7),
               fill="#AACFC0",outlier.shape=NA,na.rm=TRUE) +
  geom_point(aes(colour=a,group=a),size=2.5,na.rm=TRUE,
    position=position_jitterdodge({seed}jitter.width=.32,jitter.height=.09,dodge.width=.7,reverse=TRUE)) +
  scale_colour_discrete(guide="none"){extra}
print(p)
""",
        encoding="utf-8",
    )
    opened, _ = _round_trip(
        source,
        [_brush(1, "facecolor", "#283950"), _edit(0, "color", "#DC5A2C")],
        """
after <- function(file) {
  pdf(NULL)
  source(file,local=new.env(parent=globalenv()),encoding="UTF-8")
  invisible(dev.off())
  # The copy runs in its own local environment. Observe the global stream
  # immediately after the print and the next draws available to the script.
  list(state=.Random.seed, following=list(sample(30,5),rnorm(4)))
}
stopifnot(identical(after("figure.R"),after(a[1])))
""",
    )
    model = opened["chart"]["model"]
    points = [s for s in model["series"] if s["kind"] == "scatter"]
    assert len(points) == 2
    assert [p["row_order"]["rows"] for p in points] == [
        list(range(0, 17, 2)),
        [*range(1, 17, 2), 17, 18, 19, 20],
    ]
    first = points[0]
    value_dim = int(formula == "k,v" and not extra)
    values = model["dataset"]["columns"][first["xy"[value_dim]]]
    assert values == [-3, 1, "", 2, 8, -3, 3, 0, 8]
    assert first["point_offsets"][2][value_dim] == 0
    _again(tmp_path)


def test_reediting_dodged_jitter_preserves_slot_edges_and_the_next_sample(tmp_path):
    source = _plot(
        tmp_path,
        """
set.seed(684L)
d <- data.frame(k=rep(c("a","b"),each=5), group=rep(c("A","B"),5),
                v=c(0,0,2,NA,1,-2,-2,3,1,4))
p <- ggplot(d,aes(k,v,group=group,colour=group)) +
  geom_point(na.rm=TRUE,position=position_jitterdodge(
    jitter.width=.24, jitter.height=0, dodge.width=.7, seed=NULL)) +
  scale_colour_discrete(guide="none")
""",
    )
    _round_trip(source, [_edit(0, "color", "#783A59")])
    _continue(tmp_path / "c.json", "twice", [_edit(1, "color", "#326E58")])
    _run_copy(
        tmp_path,
        tmp_path / "twice.R",
        """
snapshot <- function(file) {
  pdf(NULL)
  source(file, local=new.env(parent=globalenv()), encoding="UTF-8")
  invisible(dev.off())
  # Observe the next sample before rebuilding the printed object for its slot edges.
  state <- .Random.seed
  following <- rnorm(13)
  set.seed(684L)
  points <- ggplot_build(printed[[length(printed)]])$data[[1L]]
  stopifnot(all(c("xmin", "xmax") %in% names(points)))
  edges <- lapply(points[c("xmin","xmax")], as.numeric)
  list(state=state, following=following, edges=edges)
}
original <- snapshot("figure.R")
for (file in c("copy.R", "twice.R")) {
  actual <- snapshot(file)
  stopifnot(identical(original$state, actual$state),
            identical(original$following, actual$following),
            isTRUE(all.equal(original$edges, actual$edges, tolerance=1e-12)))
}
""",
    )


def test_first_jitter_edit_preserves_a_later_plots_random_stream_and_refuses_new_rows(tmp_path):
    from tests.test_chartdoc_r import _ok

    source = tmp_path / "trials.R"
    source.write_text(
        """library(ggplot2)
set.seed(838)
d <- data.frame(x=rep(1:3,2), y=c(1,2,3,1,2,NA))
if (file.exists("more")) d <- rbind(d, data.frame(x=4,y=4))
p <- ggplot(d,aes(x,y)) + geom_jitter(width=.23,height=.12,colour="navy",na.rm=TRUE) +
  geom_point(position=position_jitter(width=.24,height=0,seed=NULL),na.rm=TRUE) +
  geom_point(position=position_jitter(width=.16,height=.32,seed=835L),na.rm=TRUE)
print(p)
second <- data.frame(x=sample(1:20,8), y=rnorm(8))
print(ggplot(second, aes(x,y))+geom_jitter())
""",
        encoding="utf-8",
    )
    before = source.read_bytes()
    first, edited, copy = (tmp_path / k for k in ("first.json", "edited.json", "copy.R"))
    _ok(chartdoc.open_source(source, first, figure=1))
    result = _ok(chartdoc.edit(first, [_edit(0, "color", "#901543")], edited))
    assert chartdoc.copy_status(result["copy"]["seq"], wait=120)["state"] == "ok"
    _ok(chartdoc.write_copy(edited, copy))
    observe = """suppressPackageStartupMessages(library(ggplot2))
base <- asNamespace("base")
draw <- utils::getS3method("print", "ggplot2::ggplot", envir=base)
seen <- list()
observe <- function(x, ...) {
  number <<- number+1L
  if (number == 2L) seen[[phase]] <<- list(data=x$data, before=.Random.seed)
  draw(x, ...)
}
registerS3method("print", "ggplot2::ggplot", observe, envir=base)
for (phase in 1:2) {
  number <- 0L
  pdf(NULL)
  source(commandArgs(TRUE)[phase],local=new.env(parent=globalenv()),encoding="UTF-8")
  invisible(dev.off())
  stopifnot(number==2L)
  seen[[phase]]$after <- .Random.seed
}
stopifnot(identical(seen[[1]],seen[[2]]))
"""
    command = [rlocate.find_rscript(), "--vanilla"]
    subprocess.run(
        [*command, "-e", observe, str(source), str(copy)],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        timeout=120,
    )
    (tmp_path / "more").touch()
    error = subprocess.run(
        [*command, str(copy)],
        cwd=tmp_path,
        capture_output=True,
        timeout=120,
    )
    assert error.returncode and "散点数据行数已改变，请重新打开原脚本。".encode() in error.stderr
    refused = tmp_path / "refused.json"
    assert chartdoc.open_source(copy, refused, figure=1)["code"] == "r_jitter_rows_changed"
    assert not refused.exists() and source.read_bytes() == before


@pytest.mark.parametrize("codec,bom", [("utf-8", b"\xef\xbb\xbf"), ("gbk", b"")])
def test_long_jitter_copy_preserves_source_encoding_and_breaks_only_new_vectors(
    tmp_path, codec, bom
):
    from tavotto.rchart import jitter, scripts

    count = 5000
    original = "library(ggplot2)\r\n# 论文分组\r\nprint(ggplot(data.frame(x=1:5000),aes(x,x))+geom_jitter())"
    source = tmp_path / "original.R"
    raw = original.encode(codec)
    source.write_bytes(bom + raw)
    numbers = list(range(1, count + 1))
    model = dict(
        series=[
            dict(
                id="trial",
                x="a",
                y="a",
                point_offsets=[[0.012345678912345, -0.02345678912345]] * count,
            )
        ],
        dataset=dict(columns=dict(a=numbers)),
    )
    records = [
        dict(
            positions=[
                dict(
                    layer=1,
                    keys=["trial"],
                    levels=[1] * count,
                    swapped=False,
                    kinds=["linear", "linear"],
                )
            ]
        )
    ]
    block = jitter.write(chartdoc_r._R, dict(chart=dict(model=model)), records)
    assert max(len(line) for line in block[-1].splitlines()) < 300
    assert block[-1].count(",\n") >= 2 * (count // 10 - 1)
    result = scripts.copy_bytes(
        chartdoc_r._R,
        dict(path=str(source)),
        str(tmp_path),
        block,
        filename="copy.R",
        canvas_pt=(360, 288),
    )
    assert result.startswith(bom)
    assert raw in result and source.read_bytes() == bom + raw
    assert "\n" not in result.decode(codec).replace("\r\n", "")


def test_repainting_empty_or_translucent_distribution_fills_keeps_their_opacity(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(k = "A", value = c(-1,0,2,3,4,5,6,11))
p <- ggplot(d,aes(k,value)) +
    geom_violin(fill=NA,alpha=.4,colour="steelblue") +
    geom_boxplot(width=.24,fill="#33445566",colour="navy")
""",
    )
    opened, _ = _round_trip(
        source,
        [_brush(0, "facecolor", "#BD6E29"), _brush(1, "facecolor", "#934586")],
        """d <- ggplot_build(printed[[1]])$data
stopifnot(all(d[[1]]$fill=="#BD6E29"), all(d[[1]]$alpha==.4))
stopifnot(d[[2]]$fill=="#93458666", is.na(d[[2]]$alpha))
""",
    )
    violin, box = opened["chart"]["model"]["series"]
    assert violin["style"]["facecolor"] == "none"
    assert violin["style"]["fill_opacity"] == box["style"]["fill_opacity"] == 0.4


def test_box_and_interleaved_jitter_keep_empty_group_and_missing_ranks(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(k=rep(c("cold","warm"),c(3,6)), v=c(NA,2,2,NA,1,1,3,3,NA),
                g=c("C","B","A","C","B","A","B","A","C"))
p <- ggplot(d,aes(k,v)) +
    geom_boxplot(fill="tan",na.rm=TRUE) +
    geom_point(aes(group=g),position=position_jitter(width=1e-6,height=1e-6,seed=71L),
               size=7,alpha=.55,colour="blue",na.rm=TRUE)
""",
    )
    opened, _ = _round_trip(
        source,
        [_edit(0, "color", "#903437"), _brush(1, "facecolor", "#A6B674")],
        """d <- ggplot_build(printed[[1]])$data
stopifnot(identical(d[[1]]$fill,c("tan","#A6B674")))
stopifnot(all(d[[2]]$colour[d[[2]]$group==1]=="#903437"))
stopifnot(all(d[[2]]$colour[d[[2]]$group!=1]=="blue"),nrow(d[[2]])==9L)""",
    )
    model = opened["chart"]["model"]
    _, _, a, b, c = model["series"]
    for s, rows in zip((a, b, c), ([2, 5, 7], [1, 4, 6], [0, 3, 8]), strict=True):
        assert s["row_order"] == dict(group=a["id"], rows=rows)
        assert len(s["point_offsets"]) == len(rows)
    assert model["dataset"]["columns"][c["y"]] == ["", "", ""]
    assert all(dy == 0 for dx, dy in c["point_offsets"])
    _again(tmp_path)
