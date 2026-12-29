"""R scripts opened through the document API and run independently with Rscript."""

import codecs
import json
import struct
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from tavotto import chartdoc, chartdoc_r, chartjob
from tavotto.engine import rlocate
from tests.test_chartdoc_r import (
    _BAR,
    _colors,
    _ok,
    _renderer as _renderer,
    _title,
    pytestmark as pytestmark,
)

_DATA = """library(ggplot2)
samples <- data.frame(group = c("A", "B", "C"), value = c(8, 3, 6))
"""
_EXPR = """ggplot(samples, aes(group, value)) +
  geom_col(fill = "#47748A") +
  labs(title = "Samples")"""
_SCRIPT = _DATA + "p <- " + _EXPR + "\n"
_FILL = dict(object=_BAR, prop="facecolor", value="#AC4327")


@pytest.fixture
def script_dir(tmp_path):
    # The renderer keeps its font cache under tmp_path. Check the entire project separately.
    project = tmp_path / "project"
    project.mkdir()
    return project


def _drawn(path, figure=None):
    with tempfile.TemporaryDirectory() as work:
        args = {} if figure is None else {"figure": figure}
        facts = chartdoc_r._run(path, Path(work), **args)
        return facts["page"], _marks(Path(work) / "source.svg")


@contextmanager
def _actual_drawing(path, selected=None):
    """Record the actual page and SVG marks when R redraws during an edit or reopen."""
    read = chartdoc_r._read
    target = path.resolve()
    drawing = {}

    def observe(script, home, figure):
        facts, svg = read(script, home, figure)
        if script.resolve() == target and figure == selected:
            drawing.update(page=facts["page"], marks=chartdoc_r.display(svg))
        return facts, svg

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(chartdoc_r, "_read", observe)
        yield drawing
    assert drawing, "R did not redraw the requested figure"


def _marks(path):
    return chartdoc_r.display(path.read_text("utf-8"))


def _render(doc):
    target = doc.with_suffix(".svg")
    _ok(chartdoc.render(doc, target))
    return _marks(target)


def _checked(result):
    status = chartdoc.copy_status(_ok(result)["copy"]["seq"], wait=120)
    assert status["state"] == "ok", status


def _standalone(copy, *, codec="utf-8", cwd=None):
    argv = [rlocate.find_rscript(), "--vanilla"]
    if codec == "gbk":
        argv += ["--encoding=GBK"]
    if codec == "utf-8-sig":
        argv += ["-e", 'source(commandArgs(TRUE)[1L], encoding = "UTF-8-BOM")']
    subprocess.run(
        [*argv, str(copy)], cwd=cwd or copy.parent, check=True, capture_output=True, timeout=120
    )


def _round_trip(source, copy, *, figure=None, edits=None, inches=(5, 4)):
    original = source.read_bytes()
    folder = source.parent
    doc, edited, reset, again = (folder / f"{s}.json" for s in ("open", "edited", "undo", "again"))
    args = {} if figure is None else {"figure": figure}
    _ok(chartdoc.open_source(source, doc, **args))
    data = json.loads(doc.read_text("utf-8"))
    assert data["source"].get("figure") == figure
    if figure is None:
        assert "figure" not in data["source"]
    edits = edits or [_FILL]
    _checked(chartdoc.edit(doc, edits, edited))
    current = edited
    for gid in dict.fromkeys(e["object"] for e in edits):
        _checked(chartdoc.reset(current, gid, reset))
        current = reset
    assert _render(reset) == _render(doc)
    preview = _render(edited)
    assert preview != _render(doc)
    _ok(chartdoc.write_copy(edited, copy))
    assert source.read_bytes() == original
    assert original.removeprefix(codecs.BOM_UTF8) in copy.read_bytes()
    with _actual_drawing(copy, figure) as drawing:
        _ok(chartdoc.open_source(copy, again, **args))
    page, redrawn = drawing["page"], drawing["marks"]
    assert (page["width_pt"], page["height_pt"]) == pytest.approx(tuple(x * 72 for x in inches))
    assert not chartdoc_r._compare(redrawn, preview)
    assert not chartdoc_r._compare(redrawn, _render(again))
    assert _colors(again) == _colors(edited)
    return preview


@pytest.mark.parametrize(
    "body",
    [
        _DATA.removeprefix("library(ggplot2)\n") + _EXPR,
        _SCRIPT + "p # visible\n# not a print statement",
        _SCRIPT + "render <- function(x) { print(x); invisible(x) }\nrender(p)",
        """my_theme <- function() ggplot2::theme_classic()
ggplot2::theme_set(my_theme())
ggplot2::update_geom_defaults("col", list(fill = "#518E80"))
draw <- function(frame) frame |>
  ggplot2::ggplot(ggplot2::aes(key, value)) + ggplot2::geom_col()
data.frame(key = c("first", "second"), value = c(2, 3)) |> draw()""",
    ],
)
def test_visible_expressions_and_functions(tmp_path, body):
    source, copy = tmp_path / "test.R", tmp_path / "copy.R"
    source.write_text(body + "\n", encoding="utf-8")
    original = tmp_path / "Rplots.pdf"
    original.write_bytes(b"original")
    _round_trip(source, copy)
    assert not (tmp_path / "copy_figures").exists()
    _standalone(copy)
    assert (tmp_path / "copy_figures/Rplots.pdf").read_bytes().startswith(b"%PDF")
    assert original.read_bytes() == b"original"


def test_millimetre_sizes_keep_the_physical_svg_frame(tmp_path):
    source, copy = tmp_path / "plot.R", tmp_path / "copy.R"
    source.write_text(
        _SCRIPT + 'ggsave("plot.svg", p, width = 110, height = 95, units = "mm")\n',
        encoding="ascii",
    )
    inches = (110 / 25.4, 95 / 25.4)
    preview = _round_trip(source, copy, inches=inches)
    doc = json.loads((tmp_path / "open.json").read_text("utf-8"))
    frame = ET.fromstring(doc["scene"]).get("viewBox").split()
    assert tuple(map(float, frame[2:])) == pytest.approx(tuple(x * 72 for x in inches), abs=1e-6)
    _standalone(copy)
    assert not chartdoc_r._compare(_marks(tmp_path / "copy_figures/plot.svg"), preview)
    assert not (tmp_path / "plot.svg").exists()


@pytest.mark.parametrize(
    "codec, eol, last, mixed",
    [
        ("gbk", b"\r\n", False, False),
        ("utf-8-sig", b"\r\n", True, False),
        ("utf-8", b"\n", True, False),
        ("utf-8", b"\n", False, False),
        ("utf-8", b"\n", True, True),
        ("utf-8", b"\r\n", True, True),
    ],
)
def test_encoding_line_endings_and_comments(tmp_path, codec, eol, last, mixed):
    source, copy = tmp_path / "局部 试验.R", tmp_path / "另存 图片.R"
    text = _SCRIPT.replace("Samples", "样本结果") + "p # 中文行尾注释" + "\n" * last
    body = text.encode(codec).replace(b"\n", eol)
    if mixed:
        minority = b"\n" if eol == b"\r\n" else b"\r\n"
        body = body.replace(eol, minority, 1).removesuffix(eol) + minority
    source.write_bytes(body)
    _round_trip(source, copy, edits=[_title(0, "text", "改后标题\n下行 €")])
    output = copy.read_bytes()
    assert output.startswith(codecs.BOM_UTF8) == (codec == "utf-8-sig")
    assert output.endswith(eol) == last
    header, original, closing = output.partition(body.removeprefix(codecs.BOM_UTF8))
    assert original == body.removeprefix(codecs.BOM_UTF8)
    for added in (header, closing):
        assert added.count(eol) > 0
        assert b"\n" not in added.replace(eol, b"") and b"\r" not in added.replace(eol, b"")
    assert "改后标题" in output.decode(codec)
    if codec == "gbk":
        assert b"\\u20ac" in output
    _standalone(copy, codec=codec, cwd=tmp_path.parent)
    assert (tmp_path / "另存 图片_figures/Rplots.pdf").read_bytes().startswith(b"%PDF")


@pytest.mark.parametrize(
    "call, filename, inches",
    [
        ('pdf(file = "result.pdf", width = 7, height = 5)', "result.pdf", (7, 5)),
        (
            'grDevices::png("result.png", width = 1200, height = 720, res = 240)',
            "result.png",
            (5, 3),
        ),
        ('grDevices::svg("result.svg", height = 4.5, width = 6)', "result.svg", (6, 4.5)),
        (
            "seen <- 0L\n pdf(onefile = { seen <- seen + 1L; TRUE }, width = 5, height = 4)"
            "\n stopifnot(seen == 1L)",
            "Rplots.pdf",
            (5, 4),
        ),
        (
            'options(device = "svg", width = 123)\n stopifnot(getOption("width") == 123)',
            "Rplot001.svg",
            (7, 7),
        ),
    ],
)
def test_devices_inside_a_function(tmp_path, call, filename, inches):
    source, copy = tmp_path / "source.R", tmp_path / "changed.R"
    source.write_text(
        _SCRIPT
        + f"draw <- function() {{\n {call}\n on.exit(grDevices::dev.off())\n base::print(p)\n}}\ndraw()\n",
        "utf-8",
    )
    original = tmp_path / filename
    original.write_bytes(b"old image")
    _round_trip(source, copy, inches=inches)
    assert original.read_bytes() == b"old image"
    _standalone(copy)
    drawn = (tmp_path / "changed_figures" / filename).read_bytes()
    assert original.read_bytes() == b"old image"
    if filename.endswith(".png"):
        assert struct.unpack(">II", drawn[16:24]) == (1200, 720)
    elif filename.endswith(".pdf"):
        assert drawn.startswith(b"%PDF")
    else:
        assert b"<svg" in drawn


def test_sourced_functions_cannot_bypass_the_redirected_devices(tmp_path):
    source, copy, helper = (tmp_path / name for name in ("plot.R", "copy.R", "draw.R"))
    source.write_text(_SCRIPT + 'source("draw.R")\nemit(p)\n', encoding="utf-8")
    code = b"""emit <- function(x) {
  grDevices::cairo_pdf("figure.pdf", width = 6, height = 4)
  print(x)
  dev.off()
  jpeg("figure.jpg", width = 900, height = 600, res = 150)
  print(x)
  dev.off()
  svglite::svglite("direct.svg", width = 6, height = 4)
  print(x)
  dev.off()
  ggplot2::ggsave("saved.svg", plot = x, width = 6, height = 4)
}
"""
    helper.write_bytes(code)
    names = ["figure.pdf", "figure.jpg", "direct.svg", "saved.svg"]
    for name in names:
        (tmp_path / name).write_bytes(b"original")
    preview = _round_trip(source, copy, inches=(6, 4))
    _standalone(copy)
    assert helper.read_bytes() == code
    for name in names:
        assert (tmp_path / name).read_bytes() == b"original"
        result = tmp_path / "copy_figures" / name
        assert result.stat().st_size > 100
        if name.endswith(".svg"):
            assert not chartdoc_r._compare(_marks(result), preview)


@pytest.mark.parametrize(
    "display, inches",
    [
        ("print(p)", (7, 7)),
        ("pdf.options(width = 9, height = 3)\nprint(p)", (9, 3)),
        ('pdf("test.pdf", width = 9, height = 3)\ndev.off()', (7, 7)),
    ],
)
def test_default_save_size_follows_the_configured_display_device(tmp_path, display, inches):
    source, copy = tmp_path / "plot.R", tmp_path / "copy.R"
    source.write_text(
        _SCRIPT + display + '\nggsave("auto.svg")\n',
        encoding="utf-8",
    )
    preview = _round_trip(source, copy, inches=inches)
    _standalone(copy)
    assert not chartdoc_r._compare(_marks(tmp_path / "copy_figures" / "auto.svg"), preview)
    assert not (tmp_path / "auto.svg").exists() and not (tmp_path / "test.pdf").exists()


def test_relative_data_and_data_pipes_survive_saving_elsewhere(tmp_path):
    home = tmp_path / "脚本 输入"
    home.mkdir()
    target = tmp_path / "other folder"
    target.mkdir()
    source, copy = home / "study.R", target / "paper.R"
    csv = home / "输入 表.csv"
    data = b"Label,early,late\nA,2,3\nB,7,5\nC,4,6\n"
    csv.write_bytes(data)
    source.write_text(
        """library(ggplot2)
library(dplyr)
observations <- readr::read_csv("输入 表.csv", show_col_types = FALSE) %>%
  filter(Label != "C") %>%
  tidyr::pivot_longer(cols = c(early, late), names_to = "time", values_to = "count")
write.csv(observations, "processed.csv", row.names = FALSE)
saveRDS(read.csv("processed.csv"), "processed.rds")
observations <- readRDS("processed.rds")
p <- observations %>% ggplot(aes(Label, count, fill = time)) + geom_col(position = "dodge")
ggplot2::ggsave("counts.svg", p, width = 96, height = 64, units = "mm", scale = 1.5)
""",
        encoding="utf-8",
    )
    preview = _round_trip(source, copy, inches=(144 / 25.4, 96 / 25.4))
    assert set(home.iterdir()).isdisjoint({home / "counts.svg", home / "paper_figures"})
    assert list(target.iterdir()) == [copy]
    for intermediate in (home / "processed.csv", home / "processed.rds"):
        intermediate.unlink(missing_ok=True)
    _standalone(copy, cwd=tmp_path)
    assert not chartdoc_r._compare(_marks(target / "paper_figures" / "counts.svg"), preview)
    assert b'"A","early",2' in (home / "processed.csv").read_bytes()
    assert (home / "processed.rds").stat().st_size > 0
    assert not list((target / "paper_figures").glob("processed.*"))
    assert csv.read_bytes() == data
    assert not (home / "counts.svg").exists()


def _choices(source):
    doc = source.parent / "choose.json"
    answer = chartdoc.open_source(source, doc)
    assert not answer["ok"] and answer["code"] == "r_figure_choice", answer
    assert not doc.exists()
    return answer["params"]["figures"]


def test_pasted_evaluated_and_sourced_copies_keep_their_own_output(tmp_path):
    source, copy = tmp_path / "plot.R", tmp_path / "副本 脚本.R"
    source.write_text(_SCRIPT + 'ggsave("old.svg", p, width = 5, height = 4)\n', "utf-8")
    preview = _round_trip(source, copy)
    checks = []
    for mode in ("console", "eval", "sys.source"):
        folder = tmp_path / mode
        folder.mkdir()
        renamed = folder / "moved.R"
        renamed.write_bytes(copy.read_bytes())
        original = folder / "old.svg"
        original.write_bytes(b"keep this file")
        name = renamed.stem if mode == "sys.source" else copy.stem
        foreign = folder / f"{name}_figures"
        foreign.mkdir()
        output = folder / f"{name}_figures2" / "old.svg"
        checks.append((original, foreign, output))

    # A bare console still reads stdin. Run eval and sys.source consecutively
    # from different directories in one real R session, with caller.R as --file.
    command = [rlocate.find_rscript(), "--vanilla"]
    console = subprocess.run(
        [*command, "-"],
        cwd=tmp_path / "console",
        input=copy.read_bytes(),
        capture_output=True,
        timeout=120,
    )
    runner = tmp_path / "eval/caller.R"
    runner.write_text(
        'evaluated <- try(eval(parse(file = "moved.R")), silent = TRUE)\n'
        'setwd("..")\n'
        'sys.source("sys.source/moved.R")\n'
        'stopifnot(!inherits(evaluated, "try-error"))\n',
        encoding="utf-8",
    )
    paired = subprocess.run(
        [*command, str(runner)], cwd=runner.parent, capture_output=True, timeout=120
    )
    for original, foreign, output in checks:
        assert original.read_bytes() == b"keep this file"
        assert not list(foreign.iterdir())
        assert not (original.parent / "caller_figures").exists()
        assert output.exists() and not chartdoc_r._compare(_marks(output), preview)
    assert console.returncode == paired.returncode == 0
    assert not (tmp_path / "old.svg").exists()


def test_show_then_save_same_size_uses_one_figure_and_protects_other_files(tmp_path):
    source, copy = tmp_path / "plot.R", tmp_path / "version 2.R"
    original = [tmp_path / "first" / "chart.svg", tmp_path / "second" / "chart.svg"]
    for path in original:
        path.parent.mkdir()
        path.write_bytes(b"keep")
    foreign = tmp_path / "version 2_figures"
    foreign.mkdir()
    (foreign / "chart.svg").write_bytes(b"foreign")
    source.write_text(
        _SCRIPT
        + f"""pdf.options(compress = FALSE)
print(p)
ggsave("chart.svg", path = "first", width = 15.24, height = 10.16, units = "cm")
write_plot <- ggplot2::ggsave
write_plot(plot = p, filename = {json.dumps(original[1].as_posix(), ensure_ascii=False)}, width = 6, height = 4)
write_plot("chart.png", p, device = png, width = 900, height = 600, units = "px", dpi = 150)
""",
        encoding="utf-8",
    )
    preview = _round_trip(source, copy, edits=[_title(0, "text", "ZZZZ")], inches=(6, 4))
    assert list(tmp_path.glob("*_figures*")) == [foreign]
    for run in range(2):
        _standalone(copy, cwd=tmp_path.parent)
        generated = set(tmp_path.glob("*_figures*")) - {foreign}
        assert len(generated) == 1
        if run == 0:
            ours = generated.pop()
        else:
            assert generated == {ours}
        assert b"ZZZZ" in (ours / "Rplots.pdf").read_bytes()
        assert struct.unpack(">II", (ours / "chart.png").read_bytes()[16:24]) == (900, 600)
        svg = list(ours.rglob("chart.svg"))
        assert len(svg) == 2
        for path in svg:
            assert not chartdoc_r._compare(_marks(path), preview)
    # A user file in a formerly owned location must survive the next run too.
    (ours / "chart.png").write_bytes(b"manually replaced")
    _standalone(copy)
    assert (ours / "chart.png").read_bytes() == b"manually replaced"
    assert (foreign / "chart.svg").read_bytes() == b"foreign"
    assert all(p.read_bytes() == b"keep" for p in original)
    assert not (tmp_path / "chart.png").exists()
    assert not (tmp_path / "Rplots.pdf").exists()


def test_same_plot_in_two_sizes_and_reediting_the_copy(script_dir):
    source, copy, next_copy = (script_dir / name for name in ("plot.R", "changed.R", "revised.R"))
    source.write_text(
        _SCRIPT
        + """p
ggsave("wide.svg", width = 8, height = 4)
ggsave("short.svg", plot = p, width = 5, height = 3)
ggsave("also-wide.pdf", p, width = 8, height = 4)
""",
        encoding="utf-8",
    )
    assert _choices(source) == [
        dict(index=1, title="Samples", width_in=8, height_in=4),
        dict(index=2, title="Samples", width_in=5, height_in=3),
    ]
    assert set(script_dir.iterdir()) == {source}
    before = _drawn(source, 1)
    short = _round_trip(source, copy, figure=2, inches=(5, 3))
    assert _drawn(copy, 1) == before
    wide = _round_trip(
        copy, next_copy, figure=1, edits=[_title(0, "text", "New\nTitle")], inches=(8, 4)
    )
    assert not chartdoc_r._compare(_drawn(next_copy, 2)[1], short)
    assert not list(script_dir.glob("*_figures*"))
    _standalone(next_copy)
    output = script_dir / "revised_figures"
    assert not chartdoc_r._compare(_marks(output / "short.svg"), short)
    assert not chartdoc_r._compare(_marks(output / "wide.svg"), wide)
    assert (output / "also-wide.pdf").read_bytes().startswith(b"%PDF")
    assert not (script_dir / "changed_figures").exists()


def test_selection_follows_draw_order_in_functions_and_ignores_assignments(script_dir):
    source, copy = script_dir / "plot.R", script_dir / "edited.R"
    source.write_text(
        _SCRIPT
        + """unused <- p + ggtitle("Unused")
tavotto_bar <- function(...) stop("not the helper")
draw_all <- function(plot) {
  for (label in c("One", "Two")) print(plot + labs(title = label))
  plot + labs(title = NULL)
}
draw_all(p)
ggplot(samples, aes(group, value)) + geom_point() + ggtitle("Points")
ggplot(samples, aes(group, value)) + geom_text(aes(label = group)) + ggtitle("Text")
""",
        encoding="utf-8",
    )
    assert _choices(source) == [
        dict(index=1, title="One"),
        dict(index=2, title="Two"),
        dict(index=3, title=""),
        dict(index=4, title="Points"),
        dict(index=5, title="Text"),
    ]
    result = chartdoc.open_source(source, script_dir / "unsupported.json", figure=5)
    assert not result["ok"] and result["code"] == "r_geometry_unrecognised"
    assert set(script_dir.iterdir()) == {source}
    points, reopened = script_dir / "points.json", script_dir / "points-copy.json"
    _ok(chartdoc.open_source(source, points, figure=4))
    before = json.loads(points.read_bytes())
    assert before["chart"]["model"]["series"][0]["kind"] == "scatter"
    _round_trip(source, copy, figure=2)
    _ok(chartdoc.open_source(copy, reopened, figure=4))
    after = json.loads(reopened.read_bytes())
    assert before["source"]["figure"] == after["source"]["figure"] == 4
    assert before["chart"]["model"] == after["chart"]["model"]
    assert _render(points) == _render(reopened)
    assert _choices(copy) == _choices(source)
    for i in (1, 3):
        assert _drawn(source, i) == _drawn(copy, i)
    _standalone(copy)


def test_object_changes_and_drawing_defaults_are_frozen_at_each_draw(tmp_path):
    source, copy = tmp_path / "plot.R", tmp_path / "copy.R"
    source.write_text(
        _DATA
        + """p <- ggplot(samples, aes(group, value)) + geom_col()
update_geom_defaults("col", list(fill = "#224466"))
print(p)
update_geom_defaults("col", list(fill = "#338877"))
print(p)
p$data$value[1L] <- 27
print(p)
theme_set(theme_classic())
print(p)
p$layers[[1L]]$aes_params$fill <- "#BB3311"
print(p)
p$layers[[1L]]$geom_params$width <- 0.6
print(p)
""",
        encoding="utf-8",
    )
    assert _choices(source) == [dict(index=i, title="") for i in range(1, 7)]
    _round_trip(source, copy, figure=1)
    assert set(v[0].upper() for v in _colors(tmp_path / "open.json").values()) == {"#224466"}
    for i in range(2, 7):
        assert _drawn(source, i) == _drawn(copy, i)
    _standalone(copy)


def test_reuse_distinguishes_the_figure_even_with_an_unchanged_source(tmp_path):
    source = tmp_path / "plot.R"
    source.write_text(_SCRIPT + 'print(p)\np <- p + labs(title = "Next")\nprint(p)\n', "utf-8")
    assert _choices(source) == [dict(index=1, title="Samples"), dict(index=2, title="Next")]
    with chartjob.reusing():
        first = chartdoc_r._facts(source, 1)
        second = chartdoc_r._facts(source, 2)
        assert first["titles"] != second["titles"]
        assert chartdoc_r._facts(source, 1) == first


def test_mapping_dependencies_and_in_place_scale_changes_are_distinct(tmp_path):
    source, copy = tmp_path / "script.R", tmp_path / "version.R"
    source.write_text(
        _DATA
        + """k <- adjust_by <- 1
factors <- new.env()
factors$ratio <- 1
adjust <- function(x) x * adjust_by
p <- ggplot(samples, aes(group, adjust(value * k * factors$ratio))) +
  geom_col() + scale_y_continuous(limits = c(0, 100)) + labs(y = "Adjusted")
print(p)
k <- 2
print(p)
factors$ratio <- 2
print(p)
adjust_by <- 2
print(p)
scale <- p$scales$get_scales("y")
scale$limits <- c(0, 200)
print(p)
""",
        encoding="utf-8",
    )
    assert _choices(source) == [dict(index=i, title="") for i in range(1, 6)]
    before = {i: _drawn(source, i) for i in range(1, 6)}
    assert all(before[i] != before[i + 1] for i in range(1, 5))
    _round_trip(source, copy, figure=2)
    for i in (1, 3, 4, 5):
        assert _drawn(copy, i) == before[i]
    _standalone(copy)


def test_scale_callbacks_can_change_between_display_and_save(tmp_path):
    source = tmp_path / "plot.R"
    source.write_text(
        _SCRIPT
        + """pdf.options(compress = FALSE)
prefix <- "prior"
p <- p + scale_x_discrete(labels = function(x) paste(prefix, x))
print(p)
prefix <- "later"
ggsave("saved.svg", plot = p, width = 5, height = 4)
unrelated <- 42
ggsave("again.svg", plot = p, width = 5, height = 4)
""",
        encoding="utf-8",
    )
    assert _choices(source) == [dict(index=i, title="Samples") for i in (1, 2)]
    before = {i: _drawn(source, i) for i in (1, 2)}
    assert any(mark.get("text") == "prior A" for mark in before[1][1])
    assert any(mark.get("text") == "later A" for mark in before[2][1])
    for i in (1, 2):
        copy = tmp_path / f"edited-{i}.R"
        preview = _round_trip(source, copy, figure=i, edits=[_title(0, "text", "ZZZZ")])
        assert _drawn(copy, 3 - i) == before[3 - i]
        _standalone(copy)
        output = tmp_path / f"edited-{i}_figures"
        assert (b"ZZZZ" in (output / "Rplots.pdf").read_bytes()) == (i == 1)
        for name in ("saved.svg", "again.svg"):
            expected = preview if i == 2 else before[2][1]
            assert not chartdoc_r._compare(_marks(output / name), expected)


@pytest.mark.parametrize(
    "update",
    [
        """label <- function(x, pre = tag) paste(pre, x)
p <- p + scale_x_discrete(labels = function(x) label(x))""",
        "p <- p + scale_y_continuous(breaks = ~seq(0, 8, by = 2 * tag))",
        "p <- p + scale_y_continuous(limits = function(x) c(0, 9 * tag))",
        """p <- ggplot(samples, aes(group, value)) +
  geom_col(data = function(x) transform(x, value = value * tag)) + labs(title = "Samples")""",
    ],
)
def test_callbacks_follow_helpers_defaults_and_formulas(tmp_path, update):
    source = tmp_path / "plot.R"
    source.write_text(
        _SCRIPT + f"tag <- 1\n{update}\nprint(p)\nunrelated <- 42\nprint(p)\ntag <- 2\nprint(p)",
        encoding="utf-8",
    )
    assert _choices(source) == [dict(index=i, title="Samples") for i in (1, 2)]
    assert _drawn(source, 1) != _drawn(source, 2)


@pytest.mark.parametrize(
    ("assign", "lookup"),
    [("<-", 'get("prefix")'), ("<-", 'base::get0("prefix")'), ("<<-", "prefix")],
)
def test_each_draw_keeps_the_value_seen_by_the_scale(script_dir, assign, lookup):
    source = script_dir / "plot.R"
    script = (
        _SCRIPT
        + f"""prefix {assign} "prior"
p <- p + scale_x_discrete(labels = function(x) paste({lookup}, x))
print(p)
unrelated <- 42
print(p)
prefix {assign} "later"
ggsave("saved.svg", p, width = 5, height = 4)
"""
    )
    source.write_bytes(script.encode())
    assert _choices(source) == [dict(index=i, title="Samples") for i in (1, 2)]
    for i, expected in enumerate(("prior A", "later A"), 1):
        assert any(mark.get("text") == expected for mark in _drawn(source, i)[1])
    assert list(script_dir.iterdir()) == [source] and source.read_bytes() == script.encode()


@pytest.mark.parametrize(
    "callback",
    [
        'label <- function(x) { prefix <- "Study"; paste(prefix, x) }',
        """settings <- list(prefix = "Study")
label <- function(x) paste(settings$prefix, x)""",
        """factory <- function(use = FALSE, extra = stop("unused argument was forced")) {
  function(x) if (use) paste(extra, x) else paste("Study", x)
}
label <- factory()""",
        """makeActiveBinding("unused", function() stop("unnecessary lookup"), environment())
label <- function(x) if (FALSE) paste(unused, x) else paste("Study", x)""",
        """factory <- function(extra = writeLines("unexpected", "forced.txt")) {
  function(x) if (FALSE) paste(extra, x) else paste("Study", x)
}
label <- factory()""",
        """settings <- new.env()
settings$prefix <- "Study"
delayedAssign("unused", stop("unnecessary lookup"), assign.env = settings)
makeActiveBinding("other", function() stop("unnecessary lookup"), settings)
label <- function(x) paste(settings$prefix, x)""",
    ],
    ids=["local", "member", "lazy", "active", "lazy-write", "environment"],
)
def test_selection_ignores_local_names_and_does_not_force_bindings(script_dir, callback):
    source = script_dir / "plot.R"
    source.write_text(
        _SCRIPT
        + f"""{callback}
p <- p + scale_x_discrete(labels = label)
print(p)
prefix <- "other"
ggsave("saved.svg", p, width = 6, height = 4)
""",
        encoding="utf-8",
    )
    page, marks = _drawn(source)
    assert (page["width_pt"], page["height_pt"]) == (432, 288)
    assert any(mark.get("text") == "Study A" for mark in marks)
    assert list(script_dir.iterdir()) == [source]


def test_an_unselected_plot_must_still_draw_in_r(script_dir):
    source = script_dir / "plot.R"
    data = (
        _SCRIPT
        + """ggsave("good.svg", p, width = 6, height = 4)
bad <- ggplot(samples, aes(group, missing_column)) + geom_col()
ggsave("bad.svg", bad, width = 6, height = 4)
"""
    ).encode()
    source.write_bytes(data)
    answer = chartdoc.open_source(source, script_dir / "doc.json", figure=1)
    assert not answer["ok"] and answer["code"] == "r_script_failed" and answer["params"] == {}
    assert set(script_dir.iterdir()) == {source} and source.read_bytes() == data


@pytest.mark.parametrize("figure", [False, True, 0, -1, 2, 1.0, "1", 2**40])
def test_invalid_selection_does_not_write_a_document(script_dir, figure):
    source = script_dir / "plot.R"
    data = (_SCRIPT + 'ggsave("original.svg", plot = p)\n').encode()
    source.write_bytes(data)
    answer = chartdoc.open_source(source, script_dir / "doc.json", figure=figure)
    assert not answer["ok"] and answer["code"] == "r_figure_index"
    assert set(script_dir.iterdir()) == {source} and source.read_bytes() == data


@pytest.mark.parametrize(
    "data, code, params",
    [
        (b"# invalid: \xff\xff\n", "r_script_encoding", {}),
        (
            (
                _SCRIPT
                + 'ggsave("custom.svg", p + theme(plot.background = element_blank()), bg = "#FEDA00", width = 6, height = 4)\n'
            ).encode(),
            "r_page_background",
            {},
        ),
        ((_SCRIPT + "stop('private text')\n").encode(), "r_script_failed", {}),
        (
            (_SCRIPT + 'ggsave("result.pdf", p)\nstop("private text")').encode(),
            "r_script_failed",
            {},
        ),
        ((_SCRIPT + 'pdf("result.pdf")\ndev.off()\n').encode(), "r_print_count", {"count": 0}),
    ],
)
def test_refusal_leaves_no_output_and_does_not_leak_r_errors(
    script_dir, caplog, data, code, params
):
    source = script_dir / "private name.R"
    source.write_bytes(data)
    answer = chartdoc.open_source(source, script_dir / "doc.json")
    if code == "r_script_failed":
        assert answer.pop("local_only") == {"message": "private text"}
    assert answer == {"ok": False, "reason": code, "code": code, "params": params}
    assert "private" not in caplog.text
    assert set(script_dir.iterdir()) == {source} and source.read_bytes() == data


def test_timeout_keeps_the_command_line_out_of_the_answer_and_logs(script_dir, monkeypatch, caplog):
    source = script_dir / "private name.R"
    data = (_SCRIPT + "print(p)\n").encode()
    source.write_bytes(data)

    def timeout(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, timeout=kwargs["timeout"], stderr=b"private data")

    monkeypatch.setattr(chartjob, "run_owned", timeout)
    answer = chartdoc.open_source(source, script_dir / "doc.json")
    assert not answer["ok"] and answer["code"] == "r_script_failed" and answer["params"] == {}
    assert "private" not in repr(answer) + caplog.text
    assert set(script_dir.iterdir()) == {source} and source.read_bytes() == data
