"""R 来源经统一图表文档打开、改色、写副本、重开；以及打开时对 R 原图的逐项核对。"""

import copy
import json
import subprocess

import pytest

import tavotto.app as m
from tavotto import chartdoc, chartdoc_r
from tavotto.engine import pool, rlocate


def _missing() -> str:
    rscript = rlocate.find_rscript()
    if not rscript:
        return "本机没有 R"
    check = "for (p in c('ggplot2', 'svglite', 'jsonlite')) stopifnot(requireNamespace(p))"
    done = subprocess.run([rscript, "-e", check], capture_output=True, check=False)
    return "" if done.returncode == 0 else "R 缺少 ggplot2、svglite 或 jsonlite"


pytestmark = pytest.mark.skipif(bool(_missing()), reason=_missing() or "R 可用")

_BARS = """library(ggplot2)
d <- data.frame(cat = rep(c("A", "B", "C"), 2), group = rep(c("ctrl", "treat"), each = 3),
                value = c(3.1, 4.2, 2.0, 5.0, 6.2, 3.3))
p <- ggplot(d, aes(cat, value, fill = group)) + geom_col(position = "dodge")
print(p)
"""
_LINE = 'geom_col(position = "dodge")\n'
_SERIES, _BAR = "axes_0.barseries_0", "axes_0.barseries_0.bar_1"


@pytest.fixture(autouse=True)
def _renderer(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_WORKER_PYTHON", pool.find_worker_python())
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / "mpl"))
    monkeypatch.setitem(m.app.config, "TESTING", True)
    monkeypatch.setattr(m, "CACHE_DIR", tmp_path / "cache")
    m.reset_projects()
    yield
    m.reset_projects()


def _script(folder, extra="", name="plot.R"):
    path = folder / name
    path.write_text(_BARS.replace(_LINE, _LINE.rstrip("\n") + extra + "\n"), encoding="utf-8")
    return path


def _ok(result):
    assert result["ok"], result["reason"]
    return result


def _colors(document):
    seen = chartdoc.values(json.loads(document.read_text(encoding="utf-8")))
    return {g: (v["facecolor"], v.get("edgecolor")) for g, v in seen.items() if ".bar_" in g}


@pytest.mark.parametrize(
    "theme",
    ["gray", "bw", "classic", "linedraw", "minimal"],
)
def test_opens_each_theme(tmp_path, theme):
    _ok(chartdoc.open_source(_script(tmp_path, f" + theme_{theme}()"), tmp_path / "d.json"))


@pytest.mark.parametrize(
    "steps",
    [
        [(_SERIES, "facecolor", "#228833")],
        [(_SERIES, "edgecolor", "#000000")],
        [(_BAR, "edgecolor", "#000000")],
        [(_BAR, "facecolor", "#111111"), (_SERIES, "facecolor", "#228833")],
        [(_SERIES, "facecolor", "#228833"), (_BAR, "facecolor", "#111111")],
    ],
)
def test_written_copy_looks_like_the_edited_figure(tmp_path, steps):
    source, document = _script(tmp_path), tmp_path / "d.json"
    _ok(chartdoc.open_source(source, document))
    for gid, prop, value in steps:
        _ok(chartdoc.edit(document, [dict(object=gid, prop=prop, value=value)], document))
    original, copy_path = source.read_bytes(), tmp_path / "copy.R"
    _ok(chartdoc.write_copy(document, copy_path))
    _ok(chartdoc.open_source(copy_path, tmp_path / "again.json"))
    assert _colors(tmp_path / "again.json") == _colors(document)
    assert source.read_bytes() == original


@pytest.mark.parametrize(
    ("extra", "reason"),
    [
        (" + facet_wrap(~group)", "分面"),
        (" + coord_flip()", "坐标系"),
        (' + scale_fill_manual(values = c("red", "red"))', "同一种颜色"),
        (' + scale_fill_discrete(breaks = c("treat", "ctrl"))', "图例"),
        (" + theme_void()", "刻度字"),
    ],
)
def test_refuses_what_it_cannot_express(tmp_path, extra, reason):
    result = chartdoc.open_source(_script(tmp_path, extra), tmp_path / "d.json")
    assert not result["ok"] and reason in result["reason"]
    assert not (tmp_path / "d.json").exists()


def test_refuses_to_give_two_groups_the_same_colour(tmp_path):
    source, document = _script(tmp_path), tmp_path / "d.json"
    _ok(chartdoc.open_source(source, document))
    change = dict(object=_SERIES, prop="facecolor", value="#00BFC4")
    _ok(chartdoc.edit(document, [change], document))
    assert not chartdoc.write_copy(document, tmp_path / "copy.R")["ok"]
    assert not (tmp_path / "copy.R").exists()


def _drop_minor_step(found):
    for edit in found["overrides"]:
        if edit["prop"] == "minor_step":
            edit["value"] = 0.0


def _taller_bar(found):
    found["dataset"]["columns"]["value_g1"][0] *= 1.1


def _extra_frame(found):
    found["overrides"].append(dict(gid="axes_0", prop="spine_top", value=True))


def _wrong_paper(found):
    found["axes"][0]["background"] = {"color": "#FFEEEE", "alpha": 1}


@pytest.mark.parametrize(
    ("spoil", "said"),
    [
        (_drop_minor_step, "网格线"),
        (_taller_bar, "柱子"),
        (_extra_frame, "边框"),
        (_wrong_paper, "底色"),
    ],
)
def test_opening_check_catches_a_wrong_drawing(tmp_path, spoil, said):
    # 小数量级的值：步长一旦丢位数就会画成另一套网格。
    source = _script(tmp_path)
    source.write_text(
        source.read_text("utf-8").replace("value = c(", "value = 0.001 * c("), "utf-8"
    )
    engine = chartdoc.engine_identity()
    _, found = chartdoc_r.draft(source)

    def render(draft):
        return chartdoc_r._render(tmp_path, chartdoc_r._parts(draft, engine))

    fitted = chartdoc_r.calibrate(found, render)
    assert chartdoc_r.verify(fitted, render(fitted)) == []
    spoiled = copy.deepcopy(fitted)
    spoil(spoiled)
    assert any(said in line for line in chartdoc_r.verify(fitted, render(spoiled)))
