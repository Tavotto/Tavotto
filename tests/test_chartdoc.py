"""统一图表文档（试验）：两种来源经同一组入口打开、改、写副本、重开。"""

import json
import subprocess

import pytest

import tavotto.app as m
from support.originbins import manual_bins
from tavotto import chartdoc
from tavotto.engine import chartmodel, pool, rlocate

_R_BARS = """library(ggplot2)
d <- data.frame(
  cat = rep(c("A", "B", "C"), times = 2),
  group = rep(c("ctrl", "treat"), each = 3),
  value = c(3.1, 4.2, 2.0, 5.0, 6.2, 3.3)
)
p <- ggplot(d, aes(cat, value, fill = group)) +
  geom_col(position = position_dodge(width = 0.9), width = 0.9)
print(p)
"""


@pytest.fixture(autouse=True)
def _renderer(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_WORKER_PYTHON", pool.find_worker_python())
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / "mpl"))
    monkeypatch.setitem(m.app.config, "TESTING", True)
    monkeypatch.setattr(m, "CACHE_DIR", tmp_path / "cache")
    m.reset_projects()
    yield
    m.reset_projects()


def _ok(result):
    assert result["ok"], result["reason"]
    return result


def _chart(path):
    return json.loads(path.read_text(encoding="utf-8"))["chart"]["model"]


def _counts(path):
    model = _chart(path)
    columns = model["dataset"]["columns"]
    return [chartmodel.series_coordinates(s, columns)[1] for s in model["series"][1:]]


@pytest.fixture
def corner(tmp_path):
    source, document = tmp_path / "corner.opju", tmp_path / "open.json"
    source.write_bytes(manual_bins("CornerHist-stored-counts"))
    _ok(chartdoc.open_source(source, document))
    return source, document


def _histogram(document):
    return next(
        o["id"]
        for o in chartdoc.objects(document)
        if o["type"] == "series" and o["id"].startswith("axes_1.")
    )


def test_colour_edit_keeps_cached_counts_through_a_native_copy(tmp_path, corner):
    source, document = corner
    original, edited = source.read_bytes(), tmp_path / "edited.json"
    change = dict(object=_histogram(document), prop="edgecolor", value="#36905F")
    records = _ok(chartdoc.edit(document, [change], edited))["records"]
    assert [r["writable"] for r in records] == [True]
    copy, reopened = tmp_path / "copy.opju", tmp_path / "reopened.json"
    _ok(chartdoc.write_copy(edited, copy))
    _ok(chartdoc.open_source(copy, reopened))
    assert _counts(document) == _counts(reopened) == [[6, 3, 3, 3], [1, 4, 8, 3, 1]]
    _ok(chartdoc.render(edited, tmp_path / "a.svg"))
    _ok(chartdoc.render(reopened, tmp_path / "b.svg"))
    assert (tmp_path / "a.svg").read_bytes() == (tmp_path / "b.svg").read_bytes()
    assert source.read_bytes() == original


def test_sample_crossing_a_bin_is_recounted_and_saved(tmp_path, corner):
    _, document = corner
    changed = tmp_path / "changed.json"
    other = _chart(document)["dataset"]["columns"]["Book1_B"][0]
    _ok(chartdoc.set_data(document, "Book1_A", 0, other + 0.25, changed))
    assert _counts(changed) == [[2, 3, 6, 4], [1, 4, 8, 3, 1]]
    copy, reopened = tmp_path / "copy.opju", tmp_path / "reopened.json"
    records = _ok(chartdoc.write_copy(changed, copy))["records"]
    assert {r["object"] for r in records} == {"column:Book1_A", "column:Book1_D"}
    _ok(chartdoc.open_source(copy, reopened))
    assert _counts(reopened) == _counts(changed)


@pytest.mark.parametrize(
    "edits",
    [
        [dict(prop="major_step", value=4)],
        [dict(prop="major_values", value=[0, 5])],
        [dict(prop="major_mode", value="step"), dict(prop="minor_step", value=0)],
    ],
)
def test_a_style_that_does_not_reach_the_picture_is_an_error(tmp_path, corner, edits):
    _, document = corner
    data = json.loads(document.read_text(encoding="utf-8"))
    ticks = "axes_0.xticks"
    # 去掉来源自带的刻度开关，让这几条覆盖单独面对引擎的默认档位。
    data["source_overrides"] = [e for e in data["source_overrides"] if e["gid"] != ticks]
    if edits[-1]["prop"] == "minor_step":
        edits = [dict(prop="minor_mode", value="step"), edits[-1]]
    data["overrides"] = [dict(gid=ticks, **e) for e in edits]
    document.write_text(json.dumps(data), encoding="utf-8")
    result = chartdoc.validate(document)
    assert not result["ok"] and ticks in result["reason"]


def _has_ggplot():
    rscript = rlocate.find_rscript()
    if not rscript:
        return False
    probe = 'quit(status = !requireNamespace("ggplot2", quietly = TRUE))'
    return subprocess.run([rscript, "-e", probe], capture_output=True).returncode == 0


@pytest.mark.skipif(not _has_ggplot(), reason="没有 R 或 ggplot2（not_run，不是绿）")
def test_recolouring_one_r_bar_leaves_the_others(tmp_path):
    script, document = tmp_path / "bars.R", tmp_path / "open.json"
    script.write_text(_R_BARS, encoding="utf-8")
    _ok(chartdoc.open_source(script, document))
    bars = [o for o in chartdoc.objects(document) if o["type"] == "bar"]
    target = next(o["id"] for o in bars if o["series_name"] == "treat" and o["category_index"] == 1)
    edited, copy, reopened = tmp_path / "e.json", tmp_path / "copy.R", tmp_path / "r.json"
    _ok(chartdoc.edit(document, [dict(object=target, prop="facecolor", value="#222222")], edited))
    _ok(chartdoc.write_copy(edited, copy))
    _ok(chartdoc.open_source(copy, reopened))

    def colours(path):
        shown = chartdoc.values(json.loads(path.read_text(encoding="utf-8")))
        return {o["id"]: shown[o["id"]]["facecolor"] for o in bars}

    before, after = colours(document), colours(reopened)
    assert after == {**before, target: "#222222"} and before[target] != "#222222"
    assert script.read_text(encoding="utf-8") == _R_BARS
