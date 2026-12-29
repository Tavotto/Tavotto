"""R0 的分派边界。复用真 R 用例的依赖探测、独立项目与绘图进程。"""

import shutil
from unittest.mock import Mock

from tavotto import chartdoc, chartdoc_r
from tests.test_chartdoc_r import (
    _colors,
    _ok,
    _renderer as _renderer,
    _script,
    pytestmark as pytestmark,
)


def test_registered_geometry_handles_the_whole_round_trip(tmp_path, monkeypatch):
    # Only the registered handler is observed. Calling the bar module directly
    # would still produce a good picture but bypass a future geometry.
    registry = chartdoc_r.layers._GEOMETRIES
    bars = registry["bars"]
    handler = Mock(wraps=bars, OBJECT=bars.OBJECT)
    monkeypatch.setitem(registry, "bars", handler)
    source = tmp_path / "plot.R"
    source.write_text(
        """library(ggplot2)
d <- data.frame(x = rep(c("C", "A", "B"), 2), v = c(2, 4, 1, 5, 3, 2),
                g = rep(c("left", "right"), each = 3))
p <- ggplot(d, aes(x, v, fill = g)) + geom_col(position = "dodge")
print(p)
""",
        encoding="utf-8",
    )
    original = source.read_bytes()
    opened, edited, reset = (tmp_path / name for name in ("open.json", "edit.json", "reset.json"))
    copied, reopened = tmp_path / "copy.R", tmp_path / "again.json"
    _ok(chartdoc.open_source(source, opened))
    gid = "axes_0.barseries_0.bar_1"
    edit = dict(object=gid, prop="facecolor", value="#257048")
    changed = _ok(chartdoc.edit(opened, [edit], edited))
    assert changed["records"][0]["locators"] == [dict(category="B", group="left")]
    assert chartdoc.copy_status(changed["copy"]["seq"], wait=120)["state"] == "ok"
    undone = _ok(chartdoc.reset(edited, gid, reset))
    assert chartdoc.copy_status(undone["copy"]["seq"], wait=120)["state"] == "ok"
    assert _colors(reset) == _colors(opened)
    _ok(chartdoc.write_copy(edited, copied))
    _ok(chartdoc.open_source(copied, reopened))
    assert _colors(reopened) == _colors(edited) != _colors(opened)
    assert source.read_bytes() == original
    routed = {name for name, _, _ in handler.method_calls}
    assert {"read", "measure", "build", "verify", "data_records", "plan", "calls"} <= routed


def test_r_uses_the_installed_layer_readers_even_in_the_script_directory(tmp_path, monkeypatch):
    installed = shutil.copytree(chartdoc_r._R, tmp_path / "安装 目录")
    monkeypatch.setattr(chartdoc_r, "_R", installed)
    home = tmp_path / "图表 目录"
    home.mkdir()
    source = _script(home)
    # A sibling of the user's script must never supply the adapter's modules.
    (home / "r_layers.R").write_text('stop("unexpected module")\n', encoding="utf-8")
    monkeypatch.chdir(home)
    original = {p.name: p.read_bytes() for p in home.iterdir()}
    # Removing all readers in this isolated installation must also remove bar
    # support. A direct call to the bar reader would silently open the chart.
    with (installed / "r_layers.R").open("a", encoding="utf-8") as module:
        module.write("\ngeometries <- list()\n")
    result = chartdoc.open_source(source, home / "open.json")
    assert not result["ok"] and result["code"] == "r_not_bar"
    assert result["params"] == {}
    assert {p.name: p.read_bytes() for p in home.iterdir()} == original
