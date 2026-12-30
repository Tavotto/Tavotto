"""The same R script must protect its graphics in the app and in an ordinary R session."""

import struct
import subprocess

import pytest

from tavotto import chartdoc, chartdoc_r
from tavotto.engine import rlocate
from tests.test_chartdoc_r import _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_scripts import _SCRIPT, _drawn, _marks, _round_trip, _standalone


def test_exports_and_namespace_lookups_redirect_before_open_and_restore(tmp_path):
    names = ("one.svg", "two.svg", "three.svg", "legacy.svg", "both.svg", "old.svg")
    original = [tmp_path / name for name in names]
    for path in original:
        path.write_bytes(b"keep this file")
    source, copy = tmp_path / "plot.R", tmp_path / "copy.R"
    source.write_text(
        _SCRIPT
        + """ggplot2:::ggsave("one.svg", p, width = 5, height = 4)
save <- utils::getFromNamespace("ggsave", "ggplot2")
save("two.svg", p, width = 5, height = 4)
get("ggsave", envir = asNamespace("ggplot2"))("three.svg", p, width = 5, height = 4)
svglite::svglite(file = "legacy.svg", width = 5, height = 4)
print(p)
dev.off()
svglite::svglite(filename = "unused.svg", file = "both.svg", width = 5, height = 4)
print(p)
dev.off()
if (isTRUE(getOption("use_external"))) {
  external <- function(...) { writeLines("truncated", "old.svg"); pdf(NULL) }
  save("test.svg", p, width = 5, height = 4, device = external)
}
""",
        encoding="utf-8",
    )
    _drawn(source)
    assert all(f.read_bytes() == b"keep this file" for f in original)
    preview = _round_trip(source, copy)
    output = tmp_path / "copy_figures"
    assert not output.exists()
    assert all(f.read_bytes() == b"keep this file" for f in original)
    runner = tmp_path / "run.R"
    runner.write_text(
        """library(ggplot2)
grDevices::pdf(NULL)
state <- function() list(ggplot2::ggsave, ggsave, grDevices::pdf, pdf, grDevices::dev.off, dev.off,
                         bindingIsLocked("ggsave", asNamespace("ggplot2")),
                         bindingIsLocked("pdf", as.environment("package:grDevices")),
                         getS3method("print", "ggplot2::ggplot", envir = asNamespace("base")),
                         getOption("device"), dev.list(), dev.cur(), getHook(packageEvent("ragg", "onLoad")))
before <- state()
options(use_external = TRUE)
failed <- try(source("copy.R"), silent = TRUE)
stopifnot(inherits(attr(failed, "condition"), "tavotto_unsupported_device"),
          !dir.exists("copy_figures"), identical(state(), before))
options(use_external = FALSE)
source("copy.R")
stopifnot(identical(state(), before))
grDevices::dev.off()
""",
        encoding="utf-8",
    )
    _standalone(runner)
    assert all(f.read_bytes() == b"keep this file" for f in original)
    assert not (tmp_path / "unused.svg").exists() and not (output / "unused.svg").exists()
    for path in original[:-1]:
        assert not chartdoc_r._compare(_marks(output / path.name), preview)


def test_copy_keeps_the_callers_current_page_and_restores_its_device(tmp_path):
    source, copy = tmp_path / "plot.R", tmp_path / "copy.R"
    source.write_text(
        _SCRIPT
        + """if (isTRUE(getOption("select_existing"))) dev.set(getOption("existing"))
if (isTRUE(getOption("extra_drawing"))) {
  grid::grid.rect()
  plot(1:3)
  grid::grid.newpage()
  grid::grid.text("new page")
}
ggsave("only.svg", p, width = 5, height = 4)
""",
        encoding="utf-8",
    )
    preview = _round_trip(source, copy)
    runner = tmp_path / "run.R"
    runner.write_text(
        """library(ggplot2)
pdf("existing.pdf", width = 5.2, height = 4.7)
dev.control(displaylist = "enable")
plot(4:6)
first <- dev.cur()
pdf(NULL)
dev.set(first)
state <- function() list(dev.list(), dev.cur(), recordPlot(), graphics::plot.new,
                         grid::grid.newpage, grDevices::dev.set, dev.off)
before <- state()
source("copy.R")
stopifnot(identical(state(), before), !file.exists("copy_figures/Rplots.pdf"))
options(extra_drawing = TRUE)
source("copy.R")
stopifnot(identical(state(), before), file.exists("copy_figures/Rplots.pdf"))
options(select_existing = TRUE, existing = first)
failed <- try(source("copy.R"), silent = TRUE)
stopifnot(inherits(attr(failed, "condition"), "tavotto_unsupported_device"),
          identical(state(), before))
graphics.off()
""",
        encoding="utf-8",
    )
    _standalone(runner)
    assert not (tmp_path / "only.svg").exists()
    assert not (tmp_path / "Rplots.pdf").exists()
    assert not chartdoc_r._compare(_marks(tmp_path / "copy_figures/only.svg"), preview)


def test_package_devices_redirect_on_load_and_when_already_attached(tmp_path):
    command = 'for (p in c("ragg", "Cairo")) if (!requireNamespace(p, quietly = TRUE)) cat(p, " ")'
    missing = subprocess.run(
        [rlocate.find_rscript(), "--vanilla", "-e", command],
        check=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    ).stdout.split()
    if missing:
        pytest.skip(f"未运行包设备测试，R 缺少或无法载入 {'、'.join(missing)}")
    original = [tmp_path / name for name in ("ragg.png", "cairo.pdf", "direct.png", "plot.png")]
    for path in original:
        path.write_bytes(b"keep this file")
    source, copy = tmp_path / "plot.R", tmp_path / "copy.R"
    source.write_text(
        _SCRIPT
        + """ragg::agg_png("ragg.png", width = 600, height = 480, res = 120)
print(p)
dev.off()
Cairo::CairoPDF("cairo.pdf", width = 5, height = 4)
print(p)
dev.off()
Cairo::Cairo(width = 600, height = 480, file = "direct.png", type = "png", dpi = 120)
print(p)
dev.off()
Cairo::Cairo(width = 600, height = 480, type = "png", dpi = 120)
print(p)
dev.off()
""",
        encoding="utf-8",
    )
    _drawn(source)
    assert all(f.read_bytes() == b"keep this file" for f in original)
    _round_trip(source, copy)
    assert all(f.read_bytes() == b"keep this file" for f in original)
    runner = tmp_path / "run.R"
    runner.write_text(
        """library(Cairo)
library(ragg)
state <- function() list(CairoPDF, Cairo::CairoPDF, Cairo, Cairo::Cairo, agg_png, ragg::agg_png)
before <- state()
source("copy.R")
stopifnot(identical(state(), before))
""",
        encoding="utf-8",
    )
    _standalone(runner)
    assert all(f.read_bytes() == b"keep this file" for f in original)
    output = tmp_path / "copy_figures"
    for name in ("ragg.png", "direct.png", "plot.png"):
        assert struct.unpack(">II", (output / name).read_bytes()[16:24]) == (600, 480)
    assert (output / "cairo.pdf").read_bytes().startswith(b"%PDF")


def _save_device(folder, expression, filename="device.rds"):
    subprocess.run(
        [rlocate.find_rscript(), "--vanilla", "-e", f'saveRDS({expression}, "{filename}")'],
        cwd=folder,
        check=True,
        capture_output=True,
        timeout=120,
    )


def test_device_alias_saved_before_the_run_is_redirected(tmp_path):
    _save_device(tmp_path, "grDevices::pdf")
    _save_device(tmp_path, "list(grDevices::pdf)", "devices.rds")
    source, copy = tmp_path / "plot.R", tmp_path / "copy.R"
    names = ("old.pdf", "before.pdf", "list.pdf", "function.pdf", "source.pdf")
    original = [tmp_path / name for name in names]
    for f in original:
        f.write_bytes(b"keep this file")
    source.write_text(
        _SCRIPT
        + """open_device <- readRDS("device.rds")
open_device("old.pdf", width = 5, height = 4)
print(p)
dev.off()
readRDS("devices.rds")[[1]]("list.pdf", width = 5, height = 4)
print(p)
dev.off()
if (exists("before")) {
  before("before.pdf", width = 5, height = 4)
  print(p)
  dev.off()
  external(p)
  source("draw.R")
}
""",
        encoding="utf-8",
    )
    (tmp_path / "draw.R").write_text(
        'before("source.pdf", width = 5, height = 4)\nprint(p)\ndev.off()\n', encoding="utf-8"
    )
    _drawn(source)
    assert all(f.read_bytes() == b"keep this file" for f in original)
    _round_trip(source, copy)
    assert all(f.read_bytes() == b"keep this file" for f in original)
    runner = tmp_path / "run.R"
    runner.write_text(
        """before <- grDevices::pdf
lockBinding("before", globalenv())
makeActiveBinding("unused_binding", function() stop("binding read"), globalenv())
delayedAssign("unused_value", stop("promise forced"))
external <- function(x) {
  before("function.pdf", width = 5, height = 4)
  print(x)
  dev.off()
}
source("copy.R")
stopifnot(identical(grDevices::pdf, before), bindingIsLocked("before", globalenv()))
""",
        encoding="utf-8",
    )
    _standalone(runner)
    for f in original:
        assert f.read_bytes() == b"keep this file"
        assert (tmp_path / "copy_figures" / f.name).read_bytes().startswith(b"%PDF")


@pytest.mark.parametrize(
    "body",
    [
        'ggsave("old.svg", p, width = 5, height = 4, device = external)',
        "options(device = external)\ndev.new()\nprint(p)\ndev.off()",
        "base::options(device = external)\nplot(1:3)\nprint(p)",
        "options(list(device = external))\ngrid::grid.newpage()\nprint(p)",
        'bitmap("old.svg", type = "png16m")\nprint(p)\ndev.off()',
        'pdf(NULL)\nprint(p)\ndev2bitmap("old.svg", type = "png16m")\ndev.off()',
        """driver <- function(filename, width, height) {
  writeLines("truncated", filename)
  pdf(NULL)
}
environment(driver) <- asNamespace("grDevices")
get("driver")("old.svg", 5, 4)
print(p)
dev.off()""",
        """{
  driver <- function(filename, width, height) {
    writeLines("truncated", filename)
    pdf(NULL)
  }
  environment(driver) <- asNamespace("grDevices")
  attach(list(render = driver), name = "package:ExampleDevice")
  saved <- list(render)
  saved[[1]]("old.svg", 5, 4)
  print(p)
  dev.off()
}""",
        'pdf(NULL)\nprint(p)\ndev.off()\nopen_device <- readRDS("device.rds")\n'
        "open_device()\nprint(p)\ndev.off()",
    ],
    ids=[
        "ggsave",
        "default",
        "base_plot",
        "grid_plot",
        "bitmap",
        "dev2bitmap",
        "unknown_function",
        "attached_in_block",
        "reused_number",
    ],
)
def test_an_unmanaged_device_is_refused_before_publishing(tmp_path, body):
    tmp_path = tmp_path / "project"
    tmp_path.mkdir()
    source, output = tmp_path / "plot.R", tmp_path / "old.svg"
    output.write_bytes(b"keep this file")
    source.write_text(
        _SCRIPT
        + 'external <- function(...) { writeLines("truncated", "old.svg"); pdf(NULL) }\n'
        + body,
        encoding="utf-8",
    )
    if "readRDS" in body:
        # The raw device is hidden inside a closure and creates no file. It reuses the
        # number of a recently closed, managed device and must fail the drawing check.
        _save_device(tmp_path, "local({ driver <- grDevices::pdf; function() driver(NULL) })")
    before = {f: f.read_bytes() for f in tmp_path.iterdir()}
    result = chartdoc.open_source(source, tmp_path / "open.json")
    assert not result["ok"], result
    assert result["code"] == "r_graphics_device_unsupported" and result["params"] == {}
    assert {f: f.read_bytes() for f in tmp_path.iterdir()} == before
