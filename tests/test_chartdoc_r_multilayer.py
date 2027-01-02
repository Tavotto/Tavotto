"""Exercise the R layer contract with a test-only geometry and the real renderer."""

from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from tavotto import chartdoc, chartdoc_r
from tavotto.engine import rlocate
from tavotto.rchart import Refusal, layers, legend, svg
from tests.test_chartdoc_r import (
    _colors,
    _ok,
    _renderer as _renderer,
    _script,
    pytestmark as pytestmark,
)

# The installed adapter is unchanged. Only this copy accepts multiple layers and
# a two-point horizontal line (already a supported SVG stroke, no grid in the fixture).
_READERS = """
test_line <- list(
  name = "test_line", geoms = "GeomLine", x = c("category", "linear"),
  check = function(layer) NULL,
  check_data = function(d) stopifnot(nrow(d) == 2L, diff(d$y) == 0),
  read = function(data, painted, scale, layer) {
    list(data = painted, guide = list(aesthetic = "colour", levels = character()))
  },
  locate = function(layer, axes) {
    stopifnot(axes$x$kind %in% c("category", "linear"), axes$y$kind == "linear",
              length(axes$x$limits) == 2L, length(axes$y$limits) == 2L)
    layer
  },
  fields = function(layer) list(x = as.list(as.numeric(layer$data$x)),
    y = as.list(layer$data$y), color = hex(layer$data$colour[1]), width = stroke(layer$data$linewidth[1])),
  scale = function(guide) list()
)
geometries <- c(geometries, list(test_line))
layer_readers <- function(layers) lapply(layers, layer_reader)
"""

_HELPER = """
test_line_colour <- function(plot, layer, value) {
  force(value)
  tavotto_layer(plot, layer, function(data, original, built) {
    data$colour <- value
    data
  })
}
"""


def _horizontal(node, fill, stroke):
    if node.tag not in (svg._SVG + "polyline", svg._SVG + "path"):
        return None
    values = svg._numbers(node.get("points") or node.get("d") or "")
    if len(values) == 4 and values[1] == values[3]:
        return svg.Primitive("line", tuple(values), (svg._edge(node, stroke),))
    return None


class _Line:
    OBJECT = re.compile(r"axes_0\.lines_(\d+)")

    @staticmethod
    def objects(item):
        return "lines", "lines", 1

    @staticmethod
    def read(item):
        return item["data"]

    @staticmethod
    def keys(layer):
        return ()

    @staticmethod
    def readers():
        return (_horizontal,)

    @staticmethod
    def measure(layer, panel):
        def point(dim, i):
            lo, hi = layer.axes[dim]["limits"]
            a, b = (panel["x0"], panel["x1"]) if dim == "x" else (panel["y1"], panel["y0"])
            return a + (layer.data[dim][i] - lo) * (b - a) / (hi - lo)

        points = tuple(point(d, i) for i in range(2) for d in ("x", "y"))
        return [svg.Primitive("line", points, (layer.data["color"],), layer.series[0].gid)]

    @staticmethod
    def verify(original, drawn):
        return [] if len(drawn) == 1 and original[0].matches(drawn[0]) else [{"code": "line"}]

    @staticmethod
    def build(layer, sections, marks, names, put):
        (series,) = layer.series
        key, data = series.id, layer.data
        x, y = f"x_{key}", f"value_{key}"
        sections["column_metadata"][y] = dict(label="v", result=True)
        sections["series"].append(
            dict(
                id=key,
                axes="panel",
                node=key,
                kind="line",
                x=x,
                y=y,
                style=dict(color=data["color"], linewidth=data["width"], linestyle="-"),
            )
        )

    @staticmethod
    def data_records(layer):
        (series,) = layer.series
        yield series, f"x_{series.id}", layer.data["x"]
        yield series, f"value_{series.id}", layer.data["y"]

    @staticmethod
    def plan(layer, level, record, at, given):
        assert level == 1 and record["prop"] == "color"
        record.update(writable=True)

    @staticmethod
    def helper():
        return "test_line.R"

    @staticmethod
    def calls(name, record, at):
        return [f'{name} <- test_line_colour({name}, {record["layer"]}L, "{record["after"]}")']


@pytest.fixture
def multiple(tmp_path, monkeypatch):
    installed = shutil.copytree(chartdoc_r._R, tmp_path / "adapter")
    monkeypatch.setattr(chartdoc_r, "_R", installed)
    with (installed / "r_layers.R").open("a", encoding="utf-8") as module:
        module.write(_READERS)
    (installed / "test_line.R").write_text(_HELPER, encoding="utf-8")
    monkeypatch.setitem(layers._GEOMETRIES, "test_line", _Line)
    return installed


def _source(folder, geoms, x='c("A","B")', before="", name="p"):
    script = folder / "plot.R"
    script.write_text(
        f"""library(ggplot2)
{before}
d <- data.frame(x={x}, y=c(4,3))
{name} <- ggplot(d,aes(x,y)) + theme_minimal() + theme(panel.grid=element_blank()) +
  {geoms} +
  scale_y_continuous(limits=c(0,5))
print({name})
""",
        encoding="utf-8",
    )
    return script


_MEASURE_LABELS = """
# Read the panel's actual text grob from this svglite device before closing it.
top <- grid::grid.ls(print=FALSE, recursive=FALSE)$name
stopifnot(length(top)==1L)
page <- grid::grid.get(top)
panel <- page$grobs[[which(page$layout$name=="panel")]]
labels <- Filter(function(g) inherits(g, "text"), panel$children)
stopifnot(length(labels)==1L)
label <- labels[[1L]]
grid::pushViewport(grid::viewport(gp=label$gp))
ink <- grid::calcStringMetric(as.character(label$label))
grid::popViewport()
jsonlite::write_json(
  data.frame(text=label$label, ascent=72*ink$ascent, descent=72*ink$descent),
  "label-ink.json", digits=NA)
"""


def _redrawn_labels(folder, source):
    ink = json.loads((folder / "label-ink.json").read_bytes())
    marks = svg.landmarks(source, float("inf"), ())["texts"]
    assert ink and [m["text"] for m in marks[: len(ink)]] == [str(m["text"]) for m in ink]
    metrics = [
        (mark, (ink[i]["ascent"], ink[i]["descent"]) if i < len(ink) else None)
        for i, mark in enumerate(marks)
    ]
    return chartdoc_r.display(source, text_metrics=metrics)


def _run_copy(folder, path, condition="", *, measure_labels=False):
    # Observe what the copy actually prints on its own device. Repaint the same
    # object with ggplot2, independent of the adapter and its choice of device.
    code = (
        """a <- commandArgs(TRUE)
suppressPackageStartupMessages(library(ggplot2))
draw <- utils::getS3method("print", "ggplot2::ggplot", envir=asNamespace("base"))
printed <- list()
size <- NULL
observe <- function(x, ...) {
  printed[[length(printed)+1L]] <<- x
  size <<- grDevices::dev.size("in")
  draw(x, ...)
}
registerS3method("print", "ggplot2::ggplot", observe, envir=asNamespace("base"))
# A live pdf(NULL) here would force the copy to inherit its current size.
# Leave the device unopened so pdf.options() in the script can change it.
grDevices::pdf.options(width=5, height=4)
source(a[1], local=new.env(parent=globalenv()), encoding="UTF-8")
stopifnot(length(printed)==1L, length(size)==2L, all(is.finite(size)), all(size>0))
svglite::svglite(a[2],width=size[1L],height=size[2L])
draw(printed[[1L]])
"""
        + (_MEASURE_LABELS if measure_labels else "")
        + """invisible(dev.off())
"""
        + condition
    )
    actual = folder / "redrawn.svg"
    done = subprocess.run(
        [rlocate.find_rscript(), "--vanilla", "-e", code, str(path), str(actual)],
        cwd=folder,
        capture_output=True,
        timeout=120,
    )
    assert done.returncode == 0
    source = actual.read_text(encoding="utf-8")
    return _redrawn_labels(folder, source) if measure_labels else chartdoc_r.display(source)


def _round_trip(source: Path, edits, condition="", *, measure_labels=False):
    folder = source.parent
    original = source.read_bytes()
    opened, edited, copy_path, reopened = (
        folder / n for n in ("a.json", "b.json", "copy.R", "c.json")
    )
    _ok(chartdoc.open_source(source, opened))
    result = _ok(chartdoc.edit(opened, edits, edited))
    assert chartdoc.copy_status(result["copy"]["seq"], wait=120)["state"] == "ok"
    current = edited
    for i, edit in enumerate(edits):
        reset = folder / f"undo-{i}.json"
        undone = _ok(chartdoc.reset(current, edit["object"], reset))
        current = reset
    assert chartdoc.copy_status(undone["copy"]["seq"], wait=120)["state"] == "ok"
    _ok(chartdoc.write_copy(edited, copy_path))
    redrawn = _run_copy(folder, copy_path, condition, measure_labels=measure_labels)
    _ok(chartdoc.open_source(copy_path, reopened))

    def picture(document):
        out = document.with_suffix(".svg")
        _ok(chartdoc.render(document, out))
        return out.read_bytes()

    assert picture(opened) == picture(current) != picture(edited)
    assert not chartdoc_r.picture_differs(redrawn, picture(edited))
    assert not chartdoc_r.picture_differs(redrawn, picture(reopened))
    assert _colors(edited) == _colors(reopened)
    assert source.read_bytes() == original
    return json.loads(opened.read_bytes()), result["records"]


_BIG = 'geom_col(fill="#357968",width=.8)'
_SMALL = 'geom_col(aes(y=y/2),fill="#357968",width=.45)'
_LINE = 'geom_line(aes(y=2,group=1),colour="#7148AC",lineend="square")'
_BAR = "axes_0.barseries_0.bar_1"
_SECOND = "axes_0.barseries_1.bar_1"
_TRACE = "axes_0.lines_0"


@pytest.mark.parametrize(
    "geoms,gid",
    [
        (_BIG + ' + geom_col(aes(y=y/2),fill="#3344AA",width=.35)', _SECOND),
        (_BIG + " + " + _SMALL, _SECOND),
        (_BIG + " + " + _BIG, _SECOND),
        (_BIG + " + " + _LINE, _BAR),
        (_LINE + " + " + _BIG, _BAR),
    ],
    ids=["two-bars", "same-colour", "coincident", "bars-line", "line-bars"],
)
def test_layer_identity_survives_model_and_copy(tmp_path, multiple, geoms, gid):
    source = _source(tmp_path, geoms)
    facts, found = chartdoc_r.draft(source)
    assert [item["index"] for item in facts["layers"]] == [1, 2]
    assert not {"bars", "fills", "levels"}.intersection(facts)
    with pytest.raises(KeyError):
        _ = facts["bars"]
    assert len(found["source_primitives"]) == sum(len(row[2]) for row in found["layer_plan"])
    edits = [dict(object=gid, prop="facecolor", value="#E09530")]
    if _LINE in geoms:
        edits.append(dict(object=_TRACE, prop="color", value="#195786"))
    model, records = _round_trip(source, edits)
    copy = (tmp_path / "copy.R").read_text(encoding="utf-8")
    assert copy.count("tavotto_layer <- function") == 1
    assert copy.count("tavotto_layer_bar <- function") == 1
    assert copy.count("test_line_colour <- function") == int(_LINE in geoms)
    assert "tavotto_bar <- function" not in copy
    assert [s["id"] for s in model["chart"]["model"]["series"]] == ["g1", "l2_g1"]
    assert len(model["chart"]["model"]["dataset"]["columns"]) == 4
    bar_layer = 1 if geoms.startswith(_BIG) and _LINE in geoms else 2
    assert {r["object"]: r["layer"] for r in records} == {
        gid: bar_layer,
        **({_TRACE: 3 - bar_layer} if _LINE in geoms else {}),
    }
    columns = model["chart"]["model"]["dataset"]["columns"]
    columns["value_l2_g1"][0] += 1
    columns["x_l2_g1"][0] += 0.0001
    del columns["x_g1"]
    columns["unregistered"] = [1, 2]
    changes = layers.data_records(layers.read(facts), model)
    assert len(changes) == 4
    assert all(not r["writable"] and r["reason"] == "r_data_write_unsupported" for r in changes)
    missing, x, value, extra = changes
    assert missing["layer"] == 1 and missing["after"] is None
    for data in (x, value):
        assert data["object"] == "series:l2_g1" and data["layer"] == 2
        assert data["affected"] == [_TRACE if geoms.endswith(_LINE) else gid.split(".bar_")[0]]
    assert extra["object"] == "column:unregistered" and extra["before"] is None


def test_old_document_with_an_x_edit_cannot_lose_the_change_in_a_copy(tmp_path):
    source = _script(tmp_path)
    raw = source.read_bytes()
    old, changed, copied = (tmp_path / name for name in ("old.json", "changed.json", "copy.R"))
    _ok(chartdoc.open_source(source, old))
    edits = [dict(object=_BAR, prop="facecolor", value="#338866")]
    result = _ok(chartdoc.edit(old, edits, old))
    assert chartdoc.copy_status(result["copy"]["seq"], wait=120)["state"] == "ok"
    original = old.read_bytes()
    x = json.loads(original)["chart"]["model"]["dataset"]["columns"]["x_g1"][0]
    # Even a displacement too small to trip the picture comparison is a data change.
    result = _ok(chartdoc.set_data(old, "x_g1", 0, x + 0.0001, changed))
    status = chartdoc.copy_status(result["copy"]["seq"], wait=120)
    saved = chartdoc.write_copy(changed, copied)
    assert status["state"] == "refused" and status["code"] == "r_data_write_unsupported"
    assert not saved["ok"] and saved["records"] == status["records"]
    data, color = saved["records"]
    assert not data["writable"] and data["reason"] == status["code"]
    assert data["locators"] == [{"column": "x_g1"}]
    assert data["before"][0] == x and data["after"][0] == x + 0.0001
    assert color["writable"] and color["object"] == _BAR
    assert not copied.exists() and source.read_bytes() == raw and old.read_bytes() == original


def test_linear_axis_uses_real_scale_breaks(tmp_path, multiple):
    source = _source(
        tmp_path, _LINE + " + scale_x_continuous(breaks=c(.25, .75, 1.25))", x="c(.25,1.25)"
    )
    facts, _ = chartdoc_r.draft(source)
    assert facts["axes"]["x"]["kind"] == facts["axes"]["y"]["kind"] == "linear"
    model, _ = _round_trip(source, [dict(object=_TRACE, prop="color", value="#8A6237")])
    copy = (tmp_path / "copy.R").read_text(encoding="utf-8")
    assert "tavotto_bar <- function" not in copy and "tavotto_layer_bar <- function" not in copy
    axis = model["chart"]["model"]["axes"][0]
    assert [t["value"] for t in axis["named_ticks"]["x"]] == [0.25, 0.75, 1.25]
    assert axis["xlim"] == facts["axes"]["x"]["limits"]


@pytest.mark.parametrize(
    "scale",
    ["", ' + scale_fill_manual(values=c("#FFFFFF","#000000"))'],
    ids=["default", "white-key"],
)
def test_legend_keeps_all_samples_and_merges_only_a_shared_mapping(tmp_path, multiple, scale):
    script = _script(tmp_path, ' + geom_col(aes(y=value/2), position="dodge")' + scale)
    facts, found = chartdoc_r.draft(script)
    entries = layers.read(facts)
    first, second = entries
    assert first.scale["mapping"] == second.scale["mapping"]
    keys = legend.collect(entries)
    assert [[s for s, _ in samples] for samples in keys] == [["g1", "l2_g1"], ["g2", "l2_g2"]]
    assert len(found["legends"][0]["entries"]) == 2
    assert [s["style"]["label"] for s in found["series"]] == ["ctrl", "treat"] * 2
    second.scale["mapping"] = "independent"
    assert len(legend.collect(entries)) == 4
    edit = dict(object="axes_0.barseries_3.bar_2", prop="facecolor", value="#84552C")
    _, records = _round_trip(script, [edit])
    assert records[0]["locators"] == [dict(category="C", group="treat")]
    root = ET.parse(tmp_path / "a.svg").getroot()
    first, second = [root.find(f'.//*[@id="axes_0.barseries_{i}"]') for i in range(2)]
    first[0], second[0] = second[0], first[0]
    # Unchanged counts and positions, but the bars now belong to the wrong series.
    assert layers.verify(found, ET.tostring(root, "unicode"), legend.left_edge(found))


def test_fixed_fill_has_no_group_from_a_different_layer(tmp_path, multiple):
    source = _source(tmp_path, "geom_col(aes(fill=x),width=.8) + " + _SMALL)
    facts, _ = chartdoc_r.draft(source)
    first, second = layers.read(facts)
    assert first.scale["levels"] == ["A", "B"] and second.scale["levels"] == []
    gid = "axes_0.barseries_2.bar_1"
    _, records = _round_trip(source, [dict(object=gid, prop="facecolor", value="#84552C")])
    assert records[0]["layer"] == 2 and records[0]["locators"] == [dict(category="B", group=None)]


def test_compatibility_is_only_a_read_of_the_single_layer(tmp_path, monkeypatch):
    source = _script(tmp_path)
    facts = chartdoc_r._facts(source)
    original = copy.deepcopy(facts["layers"])
    assert "bars" not in json.loads(json.dumps(facts))
    assert facts["bars"] == original[0]["data"]
    facts["bars"].clear()
    assert facts["layers"] == original

    def no_alias(self, key):
        pytest.fail(f"unexpected legacy lookup {key}")

    monkeypatch.setattr(layers.Facts, "__missing__", no_alias)
    _round_trip(source, [dict(object=_BAR, prop="facecolor", value="#338866")])


def test_unknown_geometry_refuses_without_an_output(tmp_path, multiple):
    folder = tmp_path / "input"
    folder.mkdir()
    source = _source(folder, "geom_point()")
    original = source.read_bytes()
    result = chartdoc.open_source(source, folder / "document.json")
    assert not result["ok"] and result["code"] == "r_geometry_unrecognised"
    assert not result.get("params")
    assert source.read_bytes() == original and list(folder.iterdir()) == [source]
    with pytest.raises(Refusal) as exc:
        layers.read(dict(layers=[dict(index=1, geometry="unknown")]))
    assert exc.value.reason_code == result["code"] and not exc.value.params
    # Reject ambiguous bars even if the page background is also unsupported.
    source = _source(
        folder,
        _BIG + ' + geom_col(aes(x="A"),position="identity") + '
        'theme(plot.background=element_rect(fill="red"))',
    )
    original = source.read_bytes()
    result = chartdoc.open_source(source, folder / "document.json")
    assert not result["ok"] and result["code"] == "r_duplicate_bar" and not result["params"]
    assert source.read_bytes() == original and list(folder.iterdir()) == [source]


@pytest.mark.parametrize(
    "before,extra,name,condition",
    [
        (
            'keys <- c(".chart","finish","out","shown","need","user","run","handlers","result")\n'
            'for (key in keys) assign(key, "user", envir=.GlobalEnv)',
            " + scale_x_discrete(labels=function(x) {"
            'same <- vapply(keys, function(k) identical(.GlobalEnv[[k]], "user"), TRUE); '
            'paste(if (all(same)) "A" else "B", x)})',
            "p",
            'all(vapply(bindings$keys, function(k) identical(.GlobalEnv[[k]], "user"), TRUE))',
        ),
        (
            "",
            " + scale_x_discrete(labels=function(x) {"
            'for (key in c(".chart","run","handlers","result","p","built","gt")) '
            "assign(key, 1, envir=.GlobalEnv); x})",
            "p",
            "identical(.GlobalEnv$run,1), identical(.GlobalEnv$handlers,1)",
        ),
        (
            'tavotto_bar <- function(x) paste("Label",x)',
            " + scale_x_discrete(labels=function(x) tavotto_bar(x))",
            "p",
            'identical(bindings$tavotto_bar("B"),"Label B")',
        ),
        (
            "tavotto_group <- 42",
            "",
            "tavotto_bar",
            'identical(bindings$tavotto_group,42), inherits(bindings$tavotto_bar,"ggplot")',
        ),
    ],
    ids=["global", "callback", "helper", "plot"],
)
def test_user_bindings_survive_read_and_write(tmp_path, before, extra, name, condition):
    before = 'assign("bindings", environment(), envir=.GlobalEnv)\n' + before
    source = _source(tmp_path, _BIG + extra, before=before, name=name)
    _round_trip(
        source, [dict(object=_BAR, prop="facecolor", value="#84552C")], f"stopifnot({condition})"
    )


def test_group_change_does_not_replace_a_user_function(tmp_path):
    source = _script(tmp_path)
    source.write_text(
        'assign("bindings", environment(), envir=.GlobalEnv)\n'
        "tavotto_group <- function() 11\n" + source.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    _round_trip(
        source,
        [dict(object="axes_0.barseries_1", prop="facecolor", value="#84552C")],
        "stopifnot(identical(bindings$tavotto_group(), 11))",
    )


def test_layer_reader_matches_specific_classes_first(tmp_path, monkeypatch):
    # Let r_chart.R load its own modules before the first registry lookup.
    installed = shutil.copytree(chartdoc_r._R, tmp_path / "adapter")
    monkeypatch.setattr(chartdoc_r, "_R", installed)
    with (installed / "r_layers.R").open("a", encoding="utf-8") as module:
        module.write("""
reader <- function(name) list(name=name, geoms=name, check=function(layer) NULL)
geometries <- c(geometries, list(reader("GeomStep"), reader("GeomPath"), reader("GeomRect")))
read_registered <- layer_readers
layer_readers <- function(layers) {
  stopifnot(inherits(GeomStep, "GeomPath"), inherits(GeomCol, "GeomRect"))
  stopifnot(identical(layer_reader(geom_step())$name, "GeomStep"),
            identical(layer_reader(geom_path())$name, "GeomPath"),
            identical(layer_reader(geom_col())$name, "bars"),
            identical(layer_reader(geom_bar())$name, "bars"),
            identical(layer_reader(geom_rect())$name, "GeomRect"),
            identical(layer_reader(geom_boxplot())$name, "distributions"))
  read_registered(layers)
}
""")
    facts = chartdoc_r._run(_script(tmp_path), tmp_path)
    assert facts["layers"][0]["geometry"] == "bars"


def test_layer_indices_and_primitive_claims(tmp_path, multiple, monkeypatch):
    source = _source(tmp_path, _BIG + " + " + _SMALL)
    facts = chartdoc_r._run(source, tmp_path)
    original = (tmp_path / "source.svg").read_text(encoding="utf-8")
    facts["layers"].reverse()
    found = chartdoc_r.build(facts, original)
    assert [s["id"] for s in found["series"]] == ["g1", "l2_g1"]
    for bad in (1, 0, 3, True, 2.0, "2"):
        facts["layers"][0]["index"] = bad
        with pytest.raises(Refusal) as exc:
            layers.read(facts)
        assert exc.value.reason_code == "r_layer_count"
    facts["layers"][0]["index"] = 2
    artifact = tmp_path / "doc.json"
    _ok(chartdoc.open_source(source, artifact))
    output = tmp_path / "document.svg"
    _ok(chartdoc.render(artifact, output))
    drawing = output.read_text(encoding="utf-8")
    left = float("inf")
    assert not layers.verify(found, drawing, left)
    marks = found["source_primitives"]
    assert len(marks) == 4
    for damaged in [marks[:-1], marks + marks[:1], marks[2:] + marks[:2], [marks[1], *marks[1:]]]:
        altered = dict(found, source_primitives=damaged)
        assert layers.verify(altered, drawing, left)
    assert layers.verify(dict(found, series=found["series"][::-1]), drawing, left)
    root = ET.fromstring(drawing)
    first, second = [root.find(f'.//*[@id="axes_0.barseries_{n}"]') for n in range(2)]
    first_id, second_id = first.get("id"), second.get("id")
    first.set("id", second_id)
    second.set("id", first_id)
    assert layers.verify(found, ET.tostring(root, "unicode"), left) == [dict(code="layer_order")]
    first.set("id", first_id)
    second.set("id", second_id)
    first.append(second[0])
    del second[0]
    assert layers.verify(found, ET.tostring(root, "unicode"), left) == [dict(code="layer_order")]
    second.insert(0, first[-1])
    del first[-1]
    second.append(copy.deepcopy(second[0]))
    assert layers.verify(found, ET.tostring(root, "unicode"), left)
    del second[-2:]
    assert layers.verify(found, ET.tostring(root, "unicode"), left)
    # Dropping the same mark from both drawings cannot cancel the missing claim.
    altered = dict(found, source_primitives=marks[:-1])
    assert layers.verify(altered, ET.tostring(root, "unicode"), left)
    bar_reader = layers._GEOMETRIES["bars"]
    monkeypatch.setattr(bar_reader, "readers", lambda: ())
    with pytest.raises(Refusal) as exc:
        chartdoc_r.build(facts, original)
    assert exc.value.params["differences"] == [dict(code="unclaimed_marks")]

    # Repeated claims are an error even if both readers report identical marks.
    def another_rectangle(node, fill, stroke):
        return svg.rectangle(node, fill, stroke)

    monkeypatch.setattr(bar_reader, "readers", lambda: (svg.rectangle, another_rectangle))
    with pytest.raises(Refusal) as exc:
        chartdoc_r.build(facts, original)
    assert exc.value.reason_code == "r_picture_mismatch"
    assert exc.value.params["differences"] == [dict(code="duplicate_mark")]
