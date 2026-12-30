"""R 来源经统一图表文档打开、改色、写副本、重开；以及打开时对 R 原图的逐项核对。"""

import copy
import functools
import json
import subprocess
import threading
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

import tavotto.app as m
from support import svg_mutants
from tavotto import chartdoc, chartdoc_r, chartjob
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


def _said(result):
    """The code and every parameter of a refusal, as one string to search."""
    return json.dumps([result.get("code"), result.get("params")], ensure_ascii=False)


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
        [("axes_0.barseries_0.bar_0", "facecolor", "#228833")],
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
    "extra",
    [
        " + theme(axis.text.x = element_text(angle = 45, hjust = 1))",
        " + theme(axis.text.x = element_text(angle = 45))",
        " + theme(axis.text.x = element_text(angle = 90, hjust = 1, vjust = 0.5))",
        " + theme(axis.text.x = element_text(angle = 30, hjust = 1, vjust = 1))",
        " + scale_x_discrete(guide = guide_axis(angle = 45))",
    ],
)
def test_opens_slanted_category_names(tmp_path, extra):
    _ok(chartdoc.open_source(_script(tmp_path, extra), tmp_path / "d.json"))


def test_slanted_value_labels_rotate_at_their_ticks(tmp_path):
    extra = " + theme(axis.text.y = element_text(angle = 45))"
    document = tmp_path / "d.json"
    _ok(chartdoc.open_source(_script(tmp_path, extra), document))
    opened = json.loads(document.read_bytes())
    assert "left" in opened["chart"]["model"]["axes"][0]["tick_anchors"]
    rotations = {
        o["gid"]: o["value"] for o in opened["source_overrides"] if o["prop"] == "rotation"
    }
    assert rotations["axes_0.yticks"] == 45


@pytest.mark.parametrize(
    "extra",
    [
        ' + scale_x_discrete(labels = c("Control\\ngroup", "Drug A\\nhigh dose", "C"))',
        ' + labs(x = "Treatment\\n(dose per day)", y = "Signal\\n(a.u.)")',
        ' + labs(x = "one\\ntwo\\nthree")',
        ' + labs(x = "one\\ntwo") + theme(axis.title = element_text(lineheight = 1.5))',
        ' + labs(x = "a\\nb", y = "c\\nd") + theme(axis.title.x = element_text(lineheight = 2))',
        ' + labs(fill = "Study\\narm")',
    ],
)
def test_opens_several_line_names_and_titles(tmp_path, extra):
    _ok(chartdoc.open_source(_script(tmp_path, extra), tmp_path / "d.json"))


@pytest.mark.parametrize(
    ("extra", "reason"),
    [
        (" + scale_x_discrete(guide = guide_axis(n.dodge = 2))", "r_tick_text_rearranged"),
        (
            ' + scale_fill_discrete(labels = c("Control\\nsample", "treat"))',
            "r_legend_text_multiline",
        ),
    ],
)
def test_refuses_several_lines_it_cannot_lay_out(tmp_path, extra, reason):
    got = chartdoc.open_source(_script(tmp_path, extra), tmp_path / "d.json")
    assert (got["ok"], got["code"]) == (False, reason)


def _outlined(tmp_path, args: str):
    """The two-group script with its bars drawn by ``geom_col(position = "dodge", <args>)``."""
    source = _script(tmp_path)
    text = source.read_text("utf-8")
    assert _LINE in text
    source.write_text(text.replace(_LINE, f'geom_col(position = "dodge", {args})\n'), "utf-8")
    return source


@pytest.mark.parametrize(
    "args",
    [
        'colour = "black"',
        'colour = "black", linewidth = 1',
        'colour = "white", linewidth = 0.8',
        'colour = "red", linewidth = 0',
    ],
)
def test_opens_bars_with_outlines(tmp_path, args):
    _ok(chartdoc.open_source(_outlined(tmp_path, args), tmp_path / "d.json"))


def _outline(gid, colour=None, width=None):
    given = (("edgecolor", colour), ("linewidth", width))
    return [dict(object=gid, prop=prop, value=value) for prop, value in given if value is not None]


@pytest.mark.parametrize(
    ("args", "edits"),
    [
        ('colour = "black"', _outline(_SERIES, width=3)),
        ('colour = "black"', _outline(_SERIES, "#FF0000", 3)),
        ('colour = "black", linewidth = 1', _outline(_SERIES, width=0)),
        ('colour = "black"', _outline(_BAR, width=4)),
        ("linewidth = 0.5", _outline(_SERIES, "#000000", 2)),
        ("linewidth = 0.5", _outline(_BAR, "#000000", 2)),
        (
            'colour = "black"',
            _outline(_SERIES, "#FF0000", 2)
            + [dict(object=_SERIES, prop="facecolor", value="#228833")],
        ),
        # one group: fill and outline changed together on bars that had no outline
        (
            "",
            [dict(object=_SERIES, prop="facecolor", value="#228833")]
            + _outline(_SERIES, "#FF0000", 2),
        ),
        # the whole group outlined, then one of its bars outlined differently
        ("", _outline(_SERIES, "#000000", 1) + _outline(_BAR, "#FF0000", 3)),
        ('colour = "black"', _outline(_SERIES, "#FF0000", 2) + _outline(_BAR, "#0000FF", 1)),
    ],
)
def test_written_outlines_look_like_the_preview(tmp_path, args, edits):
    """R draws the written copy the way the figure was shown, legend keys included."""
    document, copy_path = tmp_path / "d.json", tmp_path / "copy.R"
    _ok(chartdoc.open_source(_outlined(tmp_path, args), document))
    _ok(chartdoc.edit(document, edits, document))
    _ok(chartdoc.write_copy(document, copy_path))
    _ok(chartdoc.render(document, tmp_path / "preview.svg"))
    chartdoc_r._run(copy_path, tmp_path)
    drawn = [
        chartdoc_r.painted((tmp_path / name).read_text("utf-8"), float("inf"))
        for name in ("source.svg", "preview.svg")
    ]
    assert chartdoc_r._unlike(*drawn) == []
    _ok(chartdoc.open_source(copy_path, tmp_path / "again.json"))


@pytest.mark.parametrize("half", [dict(colour="#000000"), dict(width=2)])
@pytest.mark.parametrize("gid", [_SERIES, _BAR])
def test_half_an_outline_cannot_be_written(tmp_path, gid, half):
    """A colour without a width, or the reverse, would be lost without a word."""
    document = tmp_path / "d.json"
    _ok(chartdoc.open_source(_script(tmp_path), document))
    said = _ok(chartdoc.edit(document, _outline(gid, **half), document))
    assert [(r["writable"], r["reason"]) for r in said["records"]] == [(False, "r_edge_not_drawn")]
    assert not chartdoc.write_copy(document, tmp_path / "copy.R")["ok"]
    assert not (tmp_path / "copy.R").exists()


@pytest.mark.parametrize(
    ("extra", "reason"),
    [
        (" + facet_wrap(~group)", "r_facet"),
        (" + coord_polar()", "r_coordinates"),
        # a fixed aspect would move the plot sideways too when a title grows
        (" + coord_fixed()", "r_fixed_aspect"),
        (" + theme(aspect.ratio = 1)", "r_fixed_aspect"),
        (' + theme(legend.key.size = unit(3, "cm"))', "r_legend_key_size"),
        (' + guides(fill = "none")', "r_legend_hidden"),
        (' + scale_fill_discrete(guide = "none")', "r_legend_hidden"),
        (' + theme(legend.position = "none")', "r_legend_hidden"),
        (' + scale_fill_manual(values = c("red", "red"))', "r_shared_group_colour"),
        (' + scale_fill_discrete(breaks = c("treat", "ctrl"))', "r_legend_subset"),
    ],
)
def test_refuses_what_it_cannot_express(tmp_path, extra, reason):
    result = chartdoc.open_source(_script(tmp_path, extra), tmp_path / "d.json")
    assert not result["ok"] and reason in _said(result)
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
        (_drop_minor_step, "strokes_"),
        (_taller_bar, '"bars"'),
        (_extra_frame, "strokes_extra"),
        (_wrong_paper, '"background"'),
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
    wrong = chartdoc_r.verify(fitted, render(spoiled))
    assert said in json.dumps(wrong), wrong


def test_results_without_samples_are_marked_and_refused_at_edit_time(tmp_path):
    document = tmp_path / "d.json"
    _ok(chartdoc.open_source(_script(tmp_path), document))
    series = [o for o in chartdoc.objects(document) if o["type"] == "series"]
    assert series and not any(o["recomputable"] for o in series)
    said = chartdoc.set_data(document, "value_g1", 0, 9.0, tmp_path / "out.json")
    assert not said["ok"] and said["code"] == "chart_data_results_only"
    assert not (tmp_path / "out.json").exists()


@pytest.mark.parametrize(
    ("extra", "labels", "title"),
    [
        ("", ["ctrl", "treat"], "group"),
        (' + scale_fill_discrete(labels = c("同名", "同名"))', ["同名", "同名"], "group"),
        (' + scale_fill_discrete(labels = c("group", "cat"))', ["group", "cat"], "group"),
        (" + guides(fill = guide_legend(reverse = TRUE))", ["treat", "ctrl"], "group"),
        (' + guides(fill = guide_legend(title = "Guide"))', ["ctrl", "treat"], "Guide"),
        (' + labs(fill = "an unusually long legend title here")', ["ctrl", "treat"],
         "an unusually long legend title here"),
        (' + scale_fill_discrete(labels = c("a much longer control group", "t"))',
         ["a much longer control group", "t"], "group"),
        (' + scale_x_discrete(labels = c(A = "x", B = "x", C = "y"))', ["ctrl", "treat"], "group"),
        (' + theme(legend.key.size = grid::unit(30, "pt"))', ["ctrl", "treat"], "group"),
        (" + theme_grey(base_size = 7)", ["ctrl", "treat"], "group"),
        # 文字比色块高时行距由文字撑开，仍要落在 R 的位置上。
        (" + theme_grey(base_size = 20)", ["ctrl", "treat"], "group"),
        (" + theme_grey(base_size = 26)", ["ctrl", "treat"], "group"),
    ],
)  # fmt: skip
def test_legend_is_drawn_where_r_draws_it(tmp_path, extra, labels, title):
    # 打开即核对：文字、键底色、色块对 R 原图超过 0.5 pt 就打不开。
    document, svg = tmp_path / "d.json", tmp_path / "d.svg"
    _ok(chartdoc.open_source(_script(tmp_path, extra), document))
    _ok(chartdoc.render(document, svg))
    drawn = ET.fromstring(svg.read_bytes()).find(".//*[@id='axes_0.legend']")
    text = ["".join(n.itertext()).strip() for n in drawn.iter("{http://www.w3.org/2000/svg}text")]
    assert sorted(text) == sorted([title, *labels])
    assert "fill: #ebebeb" in ET.tostring(drawn, encoding="unicode")


@pytest.mark.parametrize(
    ("extra", "reason"),
    [
        (' + scale_fill_discrete(labels = c("a\\nb", "c"))', "r_legend_text_multiline"),
        (" + scale_fill_discrete(labels = expression(alpha, beta))", "r_legend_formula_text"),
        (" + guides(fill = guide_legend(ncol = 2))", "r_legend_columns"),
        (" + theme(legend.title = element_text(hjust = 0.5))", "r_legend_title_align"),
        (' + theme(legend.title.position = "bottom")', "r_legend_title_position"),
        (' + theme(legend.background = element_rect(fill = "#FFEEAA"))', "legend_paint"),
    ],
)
def test_names_the_legend_feature_it_does_not_support(tmp_path, extra, reason):
    result = chartdoc.open_source(_script(tmp_path, extra), tmp_path / "d.json")
    assert not result["ok"] and reason in _said(result), result


def test_says_when_the_scripts_font_cannot_be_drawn_here(tmp_path):
    import matplotlib
    from fontTools.ttLib import TTFont

    face = TTFont(Path(matplotlib.get_data_path()) / "fonts/ttf/DejaVuSerif.ttf")
    for name in face["name"].names:
        if name.nameID in (1, 3, 4, 6, 16):
            name.string = "TavottoTestOnly"
    font = tmp_path / "only-r-has-it.ttf"
    face.save(font)
    script = _script(tmp_path, ' + theme(text = element_text(family = "TavottoTestOnly"))')
    register = f'systemfonts::register_font("TavottoTestOnly", plain = "{font.as_posix()}")\n'
    script.write_text(register + script.read_text(encoding="utf-8"), encoding="utf-8")
    said = _ok(chartdoc.open_source(script, tmp_path / "d.json"))
    assert said["notices"] == [
        {"code": "r_font_unavailable", "params": {"family": "TavottoTestOnly"}}
    ]


def test_an_ordinary_figure_has_no_notice(tmp_path):
    said = _ok(chartdoc.open_source(_script(tmp_path), tmp_path / "d.json"))
    assert said["notices"] == []


@pytest.mark.parametrize("family", ["sans", "serif", "mono", ""])
def test_r_generic_font_names_are_not_reported_missing(tmp_path, family):
    extra = f' + theme(text = element_text(family = "{family}"))'
    said = _ok(chartdoc.open_source(_script(tmp_path, extra), tmp_path / "d.json"))
    assert said["notices"] == []


@pytest.mark.parametrize(
    "theme",
    [
        "theme_grey()",
        "theme_bw()",
        "theme_bw(base_size = 26)",
        "theme_classic()",
        "theme_minimal()",
        "theme_light()",
        "theme_linedraw()",
        'theme_bw() + theme(axis.line = element_line(colour = "red"))',
    ],
)
def test_frame_and_grid_of_common_themes_show_as_wide_as_r_draws_them(tmp_path, theme):
    # Opening compares every stroke as it shows, after clipping, to 0.1 pt of width.
    _ok(chartdoc.open_source(_script(tmp_path, f" + {theme}"), tmp_path / "d.json"))


def test_a_frame_drawn_at_full_width_is_refused(tmp_path, monkeypatch):
    real = chartdoc_r._parts

    def unclipped(found, engine):
        for axes in found["axes"]:
            axes.pop("clipped_spines", None)
        return real(found, engine)

    monkeypatch.setattr(chartdoc_r, "_parts", unclipped)
    result = chartdoc.open_source(_script(tmp_path, " + theme_bw()"), tmp_path / "d.json")
    assert not result["ok"] and "strokes_" in _said(result), result


@pytest.mark.parametrize("family", ["Courier", "Times", "serif", "mono"])
def test_y_tick_labels_sit_where_r_centres_them(tmp_path, family):
    extra = f' + theme(text = element_text(family = "{family}"))'
    seen = []
    real = chartdoc_r.verify

    def spy(found, svg):
        seen.append((found, svg))
        return real(found, svg)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(chartdoc_r, "verify", spy)
        _ok(chartdoc.open_source(_script(tmp_path, extra), tmp_path / "d.json"))
    found, svg = seen[-1]
    drawn = chartdoc_r.landmarks(svg, float("inf"), set())["texts"]
    for want in found["targets"]["tick_y"]:
        gap = min(abs(t["y"] - want["y"]) for t in drawn if t["text"] == want["text"])
        assert gap < 0.1, (want["text"], gap)


_AXIS = 'element_line(linewidth = 3, colour = "#FF0000"{})'
_TICKS = 'axis.ticks = element_line(linewidth = 2, colour = "#0000FF"), axis.ticks.length = unit(8, "pt")'
_BORDER = 'element_rect(linewidth = 4, colour = "#00AA00", fill = NA)'
# Bars reaching the bottom of the panel: they would cover a frame painted under the data.
_DOWN = " + scale_y_continuous(expand = expansion(mult = c(0, 0.1)))"


@pytest.mark.parametrize(
    "extra",
    [
        f" + theme(axis.line = {_AXIS.format('')}, {_TICKS})",
        f"{_DOWN} + theme(axis.line = {_AXIS.format('')}, {_TICKS})",
        " + theme(axis.line = " + _AXIS.format(', lineend = "round"') + f", {_TICKS})",
        " + theme(axis.line = " + _AXIS.format(', lineend = "square"') + f", {_TICKS})",
        f"{_DOWN} + theme(axis.line.x = {_AXIS.format('')}, {_TICKS})",
        f"{_DOWN} + theme(axis.line.y = {_AXIS.format('')}, {_TICKS})",
        f"{_DOWN} + theme_classic()",
        f"{_DOWN} + theme_bw() + theme(panel.border = {_BORDER}, {_TICKS})",
        f'{_DOWN} + coord_cartesian(clip = "off") + theme_bw() + theme(panel.border = {_BORDER})',
        ' + theme(panel.grid.major.x = element_line(linewidth = 2, colour = "#FFCC00"),'
        ' panel.grid.major.y = element_line(linewidth = 2, colour = "#00CCFF"))',
    ],
)
def test_line_ends_and_what_lies_over_what_are_as_r_draws_them(tmp_path, extra):
    # Opening compares what shows at every place of the frame, ticks and grid with R's.
    _ok(chartdoc.open_source(_script(tmp_path, extra), tmp_path / "d.json"))


@pytest.mark.parametrize("field", ["axis_paint", "grid_x_over_y"])
def test_wrong_line_ends_or_stacking_are_refused(tmp_path, monkeypatch, field):
    real = chartdoc_r._parts

    def plain(found, engine):
        for axes in found["axes"]:
            axes.pop(field, None)
        return real(found, engine)

    monkeypatch.setattr(chartdoc_r, "_parts", plain)
    extra = (
        f" + theme(axis.line = {_AXIS.format('')}, {_TICKS},"
        ' panel.grid.major.x = element_line(linewidth = 2, colour = "#FFCC00"),'
        ' panel.grid.major.y = element_line(linewidth = 2, colour = "#00CCFF"))'
    )
    result = chartdoc.open_source(_script(tmp_path, extra), tmp_path / "d.json")
    assert not result["ok"] and '"paint"' in _said(result), result


@pytest.mark.parametrize("end", ["square", "round"])
def test_tick_ends_are_drawn_as_the_theme_says(tmp_path, monkeypatch, end):
    ticks = f'axis.ticks = element_line(linewidth = 3, lineend = "{end}")'
    script = _script(tmp_path, f" + theme({ticks})")
    _ok(chartdoc.open_source(script, tmp_path / "d.json"))
    real = chartdoc_r._parts

    def flat(found, engine):
        for axes in found["axes"]:
            for mark in axes["tick_marks"].values():
                mark.pop("cap", None)
        return real(found, engine)

    monkeypatch.setattr(chartdoc_r, "_parts", flat)
    result = chartdoc.open_source(script, tmp_path / "plain.json")
    assert not result["ok"] and '"paint"' in _said(result), result


def _fills(first, second):
    return f' + scale_fill_manual(values = c("{first}", "{second}"))'


@pytest.mark.parametrize(
    "extra",
    [
        _fills("#FF0000", "white"),
        _fills("white", "#FF0000") + " + theme_bw()",
        _fills("#FF0000", "white") + " + theme_classic()",
        _fills("#FF0000", "black"),
        _fills("black", "#000001") + " + theme_classic()",
        _fills("black", "white") + ' + theme(panel.background = element_rect(fill = "black"))',
    ],
)
def test_opens_white_and_black_bars(tmp_path, extra):
    _ok(chartdoc.open_source(_script(tmp_path, extra), tmp_path / "d.json"))


def test_two_groups_of_one_colour_are_named_as_such(tmp_path):
    extra = _fills("white", "#FFFFFF")
    result = chartdoc.open_source(_script(tmp_path, extra), tmp_path / "d.json")
    assert result["code"] == "r_legend_colours_repeated", result


@pytest.mark.parametrize(
    "extra",
    [
        ' + xlab("cost $a$ x") + labs(fill = "{x}$_{i}$")',
        ' + scale_fill_discrete(labels = c("cost $a$ x", "a $ b"))',
        ' + scale_x_discrete(labels = c("$a$", "{x}$_{i}$", "C"))',
    ],
)
def test_dollar_signs_show_as_r_writes_them(tmp_path, extra):
    # Opening compares each text with R's, so math typesetting would be refused.
    _ok(chartdoc.open_source(_script(tmp_path, extra), tmp_path / "d.json"))


@pytest.mark.parametrize(
    "theme",
    [
        "axis.line = element_line(linetype = 2)",
        'panel.border = element_rect(fill = NA, colour = "black", linetype = 2)',
        "axis.ticks = element_line(linetype = 3, linewidth = 2)",
    ],
)
def test_a_broken_line_is_not_opened_as_a_solid_one(tmp_path, theme):
    got = chartdoc.open_source(_script(tmp_path, f" + theme({theme})"), tmp_path / "d.json")
    assert (got["ok"], got["code"]) == (False, "r_dashed_line")


@pytest.mark.parametrize(
    "labels",
    [("A", "对照组", "C"), ("浓度 (mg/L) 对照", "B", "C"), ("gyp", "对照 A", "ok 🔬")],
)
def test_category_labels_share_one_baseline_whatever_their_characters(tmp_path, labels):
    written = ", ".join(json.dumps(t, ensure_ascii=False) for t in labels)
    extra = f" + scale_x_discrete(labels = c({written}))"
    _ok(chartdoc.open_source(_script(tmp_path, extra), tmp_path / "d.json"))


@pytest.mark.parametrize("step", ["draft", "calibrate", "verify", "_parts"])
def test_an_unforeseen_failure_gives_a_stable_code_and_logs_the_error(
    tmp_path, monkeypatch, caplog, step
):
    def broken(*args, **kwargs):
        raise AttributeError("internal detail")

    monkeypatch.setattr(chartdoc_r, step, broken)
    result = chartdoc.open_source(_script(tmp_path), tmp_path / "d.json")
    assert result == {
        "ok": False,
        "reason": "chart_open_failed",
        "code": "chart_open_failed",
        "params": {},
    }
    assert "internal detail" in caplog.text


# Each kind of thing in R's drawing that the chart would drop, made by R itself.
_DROPPED = [
    ("r_dashed_grid", 'panel.grid.major.y = element_line(linetype = "dashed")'),
    ("r_dashed_line", "plot.background = element_rect(colour = 'black', linetype = 2)"),
    ("r_dashed_line", "legend.background = element_rect(colour = 'black', linetype = 3)"),
    ("r_translucent_colour", 'legend.key = element_rect(fill = alpha("red", 0.3))'),
    ("r_translucent_colour", 'legend.background = element_rect(fill = alpha("red", 0.3))'),
    ("r_line_style", 'panel.border = element_rect(fill = NA, linewidth = 4, linejoin = "bevel")'),
    ("r_gradient_fill", "legend.background = element_rect(fill = grid::linearGradient())"),
    ("r_gradient_fill", "plot.background = element_rect(fill = grid::radialGradient())"),
    (
        "r_gradient_fill",
        "panel.background = element_rect(fill = grid::pattern(grid::circleGrob(r = 0.2),"
        ' width = 0.1, height = 0.1, extend = "repeat"))',
    ),
    ("r_styled_text", 'axis.title = element_text(face = "bold")'),
    ("r_styled_text", 'axis.title.x = element_text(face = "italic")'),
    ("r_styled_text", 'legend.text = element_text(face = "italic")'),
    ("r_styled_text", 'legend.title = element_text(face = "bold.italic")'),
]


@pytest.mark.parametrize(("code", "theme"), _DROPPED)
def test_a_style_the_chart_would_drop_is_not_opened(tmp_path, code, theme):
    got = chartdoc.open_source(_script(tmp_path, f" + theme({theme})"), tmp_path / "d.json")
    assert (got["ok"], got["code"]) == (False, code), _said(got)


@pytest.mark.parametrize(
    ("code", "extra"),
    [
        ("r_gradient_fill", ", fill = grid::linearGradient()"),
        ("r_shape_unrecognised", ', key_glyph = "point"'),
        ("r_shape_unrecognised", ', key_glyph = "path"'),
        ("r_hidden_text", ', key_glyph = "text"'),
    ],
)
def test_a_drawing_the_chart_cannot_hold_is_not_opened(tmp_path, code, extra):
    source = _script(tmp_path)
    source.write_text(source.read_text("utf-8").replace(_LINE, _LINE[:-2] + extra + ")\n"), "utf-8")
    got = chartdoc.open_source(source, tmp_path / "d.json")
    assert (got["ok"], got["code"]) == (False, code), _said(got)


def test_a_bold_text_that_is_not_drawn_does_not_stop_opening(tmp_path):
    extra = ' + labs(x = NULL) + theme(axis.title.x = element_text(face = "bold"))'
    _ok(chartdoc.open_source(_script(tmp_path, extra), tmp_path / "d.json"))


@pytest.mark.parametrize(
    "theme",
    [
        'plot.background = element_rect(colour = "black", linewidth = 4, linetype = 2)',
        'legend.key = element_rect(fill = alpha("red", 0.3))',
        'legend.background = element_rect(colour = "black", linetype = 3)',
    ],
)
def test_the_picture_check_alone_sees_broken_lines_and_opacity(tmp_path, monkeypatch, theme):
    # The list of what may stand in the drawing is switched off: the comparison must still refuse.
    monkeypatch.setattr(chartdoc_r, "_unread", lambda svg: None)
    got = chartdoc.open_source(_script(tmp_path, f" + theme({theme})"), tmp_path / "d.json")
    assert (got["ok"], got["code"]) == (False, "r_picture_mismatch"), _said(got)


def test_a_faded_text_or_line_in_the_preview_is_seen(tmp_path):
    engine = chartdoc.engine_identity()
    _, found = chartdoc_r.draft(_script(tmp_path))
    render = functools.partial(lambda d: chartdoc_r._render(tmp_path, chartdoc_r._parts(d, engine)))
    fitted = chartdoc_r.calibrate(found, render)
    drawn = render(fitted)
    assert chartdoc_r.verify(fitted, drawn) == []
    for old, new, said in (
        ('<text style="', '<text style="opacity: 0.5; ', "text_color"),
        ("stroke: #ffffff", "stroke-dasharray: 4,4; stroke: #ffffff", "paint"),
        ("stroke: #ffffff", "stroke-opacity: 0.4; stroke: #ffffff", "paint"),
    ):
        assert old in drawn, old
        wrong = chartdoc_r.verify(fitted, drawn.replace(old, new))
        assert said in [d["code"] for d in wrong], (new, wrong)


_THREE = ' + labs(title = "A title", subtitle = "and a subtitle", caption = "Source: lab")'


@pytest.mark.parametrize(
    "extra",
    [
        ' + ggtitle("Expression $level$")',
        _THREE,
        ' + ggtitle("Centred") + theme(plot.title = element_text(hjust = 0.5))',
        ' + ggtitle("Right") + theme(plot.title = element_text(hjust = 1))',
        ' + labs(title = "Two line\\ntitle", caption = "one\\nlonger caption")',
        ' + labs(title = "Flush", caption = "cap") + theme(plot.title.position = "plot",'
        ' plot.caption.position = "plot")',
        ' + ggtitle("")',
        # a title almost on the panel, inside the reach of the value labels
        ' + ggtitle("Close") + theme(plot.title = element_text(margin = margin(b = 0)))',
    ],
)
def test_opens_titles_subtitles_and_captions(tmp_path, extra):
    _ok(chartdoc.open_source(_script(tmp_path, extra), tmp_path / "d.json"))


@pytest.mark.parametrize(
    ("code", "extra"),
    [
        ("r_formula_text", " + ggtitle(expression(alpha^2))"),
        ("r_title_align", ' + ggtitle("T") + theme(plot.title = element_text(hjust = 0.3))'),
        ("r_styled_text", ' + ggtitle("T") + theme(plot.title = element_text(face = "bold"))'),
        ("r_figure_titles", ' + labs(tag = "A")'),
    ],
)
def test_refuses_a_title_it_cannot_draw(tmp_path, code, extra):
    got = chartdoc.open_source(_script(tmp_path, extra), tmp_path / "d.json")
    assert (got["ok"], got["code"]) == (False, code), _said(got)


def _title(index, prop, value):
    return dict(object=f"fig.texts_{index}", prop=prop, value=value)


def _words(path):
    """Every text of one drawing with its colour, size and anchor."""
    marks = chartdoc_r.landmarks(path.read_text("utf-8"), float("inf"), set())["texts"]
    return {m["text"]: (m["color"].upper(), round(m["size"], 1), m["x"], m["y"]) for m in marks}


def test_written_titles_look_like_the_preview(tmp_path):
    document, copy_path = tmp_path / "d.json", tmp_path / "copy.R"
    _ok(chartdoc.open_source(_script(tmp_path, _THREE), document))
    said = 'New "quoted" \\ $x$ 标题'
    edits = [
        _title(0, "text", said),
        _title(0, "color", "#AA0000"),
        _title(1, "color", "#0000AA"),
        _title(2, "text", "A much longer caption than before"),
    ]
    _ok(chartdoc.edit(document, edits, document))
    _ok(chartdoc.write_copy(document, copy_path))
    _ok(chartdoc.render(document, tmp_path / "preview.svg"))
    chartdoc_r._run(copy_path, tmp_path)
    theirs, mine = _words(tmp_path / "source.svg"), _words(tmp_path / "preview.svg")
    for text in (said, "and a subtitle", "A much longer caption than before"):
        assert theirs[text][:2] == mine[text][:2], text
    # the caption is aligned right: the preview starts where R's ends minus its own width
    for text in (said, "and a subtitle"):
        assert theirs[text][2:] == pytest.approx(mine[text][2:], abs=chartdoc_r.TOLERANCE_PT)
    _ok(chartdoc.open_source(copy_path, tmp_path / "again.json"))


def test_a_written_title_size_is_the_one_asked_for(tmp_path):
    document, copy_path = tmp_path / "d.json", tmp_path / "copy.R"
    _ok(chartdoc.open_source(_script(tmp_path, _THREE), document))
    edits = [_title(0, "fontsize", 18), _title(2, "fontsize", 12)]
    _ok(chartdoc.edit(document, edits, document))
    _ok(chartdoc.write_copy(document, copy_path))
    chartdoc_r._run(copy_path, tmp_path)
    drawn = _words(tmp_path / "source.svg")
    assert (drawn["A title"][1], drawn["Source: lab"][1]) == (18.0, 12.0)
    _ok(chartdoc.open_source(copy_path, tmp_path / "again.json"))


def test_other_title_properties_are_not_written(tmp_path):
    document = tmp_path / "d.json"
    _ok(chartdoc.open_source(_script(tmp_path, _THREE), document))
    said = _ok(chartdoc.edit(document, [_title(0, "rotation", 90)], document))
    reasons = [(r["writable"], r["reason"]) for r in said["records"]]
    assert reasons == [(False, "r_write_only_title_text_size_colour")]
    assert not chartdoc.write_copy(document, tmp_path / "copy.R")["ok"]


def test_a_dollar_typed_into_a_title_shows_as_a_dollar_in_both(tmp_path):
    # The editor writes a typed dollar sign as \$.
    document, copy_path = tmp_path / "d.json", tmp_path / "copy.R"
    _ok(chartdoc.open_source(_script(tmp_path, ' + ggtitle("cost $ and $x$")'), document))
    _ok(chartdoc.edit(document, [_title(0, "text", r"T \$u\$ \$9")], document))
    _ok(chartdoc.write_copy(document, copy_path))
    _ok(chartdoc.render(document, tmp_path / "preview.svg"))
    chartdoc_r._run(copy_path, tmp_path)
    for name in ("source.svg", "preview.svg"):
        assert "T $u$ $9" in _words(tmp_path / name), name


def _redrawn(folder, path):
    """R's own drawing of a script, as the marks it paints."""
    chartdoc_r._run(path, folder)
    return chartdoc_r.display((folder / "source.svg").read_text("utf-8"))


def _previewed(folder, document):
    chartdoc.render(document, folder / "preview.svg")
    return chartdoc_r.display((folder / "preview.svg").read_text("utf-8"))


def test_slanted_names_reaching_into_the_panel_lie_over_the_bars(tmp_path):
    names = 'c("a very long category name", "another long category name", "third long name")'
    source = _script(
        tmp_path,
        f" + scale_x_discrete(labels = {names}) + theme(axis.text.x = element_text(angle = 45))",
    )
    _ok(chartdoc.open_source(source, tmp_path / "d.json"))
    marks = _previewed(tmp_path, tmp_path / "d.json")
    bars = [i for i, m in enumerate(marks) if m["kind"] == "fill" and m["paint"] == "#00BFC4"]
    text = next(i for i, m in enumerate(marks) if m.get("text") == "another long category name")
    over = [i for i in bars if chartdoc_r._overlap(marks[i], marks[text])]
    assert over and max(over) < text, "the case needs a name that reaches into a bar"


@pytest.mark.parametrize("outline", ["", ', colour = "black", linewidth = 1'])
@pytest.mark.parametrize("who", ["bar_0", "bar_1", "bar_2", "group"])
def test_a_bar_or_group_edit_looks_the_same_in_preview_copy_and_reopened(tmp_path, who, outline):
    source = _script(tmp_path)
    source.write_text(
        source.read_text("utf-8").replace('"dodge")', f'"dodge"{outline})'), encoding="utf-8"
    )
    _ok(chartdoc.open_source(source, tmp_path / "d.json"))
    gid = _SERIES if who == "group" else f"{_SERIES}.{who}"
    edits = [
        dict(object=gid, prop="facecolor", value="#22AA44"),
        dict(object=gid, prop="edgecolor", value="#112233"),
        dict(object=gid, prop="linewidth", value=2.0),
    ]
    _ok(chartdoc.edit(tmp_path / "d.json", edits, tmp_path / "e.json"))
    written = _ok(chartdoc.write_copy(tmp_path / "e.json", tmp_path / "copy.R"))
    assert written["notices"] == []
    preview = _previewed(tmp_path, tmp_path / "e.json")
    assert chartdoc_r._compare(_redrawn(tmp_path, tmp_path / "copy.R"), preview) == []
    _ok(chartdoc.open_source(tmp_path / "copy.R", tmp_path / "again.json"))
    again = _previewed(tmp_path, tmp_path / "again.json")
    assert chartdoc_r._compare(again, preview) == []
    # one bar leaves the legend key alone; the whole group takes it along
    keys = [m for m in preview if m["kind"] == "fill" and m["box"][0] > 290]
    assert ("#22AA44" in [m["paint"] for m in keys]) == (who == "group")


@pytest.mark.parametrize(
    "value",
    [
        "one\ntwo",
        "",
        "say \"x\" 'y'",
        "a\\b\\nc",
        "cost \\$5 and \\$x\\$",
        "中文标题 甲",
    ],
)
def test_a_rewritten_title_is_redrawn_by_r_and_opens_again(tmp_path, value):
    chartdoc.open_source(_script(tmp_path, _THREE), tmp_path / "d.json")
    _ok(chartdoc.edit(tmp_path / "d.json", [_title(0, "text", value)], tmp_path / "e.json"))
    _ok(chartdoc.write_copy(tmp_path / "e.json", tmp_path / "copy.R"))
    words = [m["text"] for m in _redrawn(tmp_path, tmp_path / "copy.R") if m["kind"] == "text"]
    for line in value.replace("\\$", "$").split("\n"):
        assert not line or line in words
    assert "A title" not in words
    _ok(chartdoc.open_source(tmp_path / "copy.R", tmp_path / "again.json"))


_TITLE_EDITS = {
    "title larger": [(0, "fontsize", 24.0)],
    "title smaller": [(0, "fontsize", 8.0)],
    "title two lines": [(0, "text", "one\ntwo")],
    "title emptied": [(0, "text", "")],
    "title emptied and larger": [(0, "text", ""), (0, "fontsize", 24.0)],
    "subtitle larger": [(1, "fontsize", 20.0)],
    "subtitle smaller": [(1, "fontsize", 7.0)],
    "subtitle three lines": [(1, "text", "a\nb\nc")],
    "subtitle emptied": [(1, "text", "")],
    "caption larger": [(2, "fontsize", 18.0)],
    "caption smaller": [(2, "fontsize", 6.0)],
    "caption two lines": [(2, "text", "a\nb")],
    "caption emptied": [(2, "text", "")],
    "title and subtitle": [(0, "fontsize", 22.0), (1, "text", "a\nb")],
    "all three": [(0, "text", "x\ny"), (1, "fontsize", 16.0), (2, "text", "m\nn")],
    "very large": [(0, "fontsize", 72.0), (2, "fontsize", 48.0)],
    "title after a blank line": [(0, "text", "\nT")],
    "title before a blank line": [(0, "text", "T\n")],
    "subtitle around a blank line": [(1, "text", "a\n\nb")],
    "title of blank lines only": [(0, "text", "\n")],
}


def _preview_copy_and_reopened_agree(folder, edits):
    changes = [_title(*edit) for edit in edits]
    _ok(chartdoc.edit(folder / "d.json", changes, folder / "e.json"))
    preview = _previewed(folder, folder / "e.json")
    written = _ok(chartdoc.write_copy(folder / "e.json", folder / "copy.R"))
    assert written["notices"] == []
    theirs = _redrawn(folder, folder / "copy.R")
    assert chartdoc_r._compare(theirs, preview) == []
    _ok(chartdoc.open_source(folder / "copy.R", folder / "again.json"))
    assert chartdoc_r._compare(theirs, _previewed(folder, folder / "again.json")) == []


@pytest.mark.parametrize("case", _TITLE_EDITS)
def test_page_texts_make_room_in_the_preview_as_r_does(tmp_path, case):
    _ok(chartdoc.open_source(_script(tmp_path, _THREE), tmp_path / "d.json"))
    _preview_copy_and_reopened_agree(tmp_path, _TITLE_EDITS[case])


@pytest.mark.parametrize(
    "edits",
    [
        [(0, "fontsize", 20.0)],
        [(1, "fontsize", 8.0)],
        [(0, "text", "one"), (1, "text", "s1\ns2\ns3")],
    ],
)
def test_texts_that_already_had_two_lines_make_room_too(tmp_path, edits):
    extra = ' + labs(title = "one\\ntwo", subtitle = "s1\\ns2") + theme(plot.title = element_text('
    extra += "margin = margin(8, 0, 12, 0), lineheight = 1.4, hjust = 0.5))"
    _ok(chartdoc.open_source(_script(tmp_path, extra), tmp_path / "d.json"))
    _preview_copy_and_reopened_agree(tmp_path, edits)


def test_a_title_put_back_leaves_the_picture_byte_for_byte(tmp_path):
    _ok(chartdoc.open_source(_script(tmp_path, _THREE), tmp_path / "d.json"))
    _ok(chartdoc.render(tmp_path / "d.json", tmp_path / "opened.svg"))
    opened = (tmp_path / "opened.svg").read_bytes()
    size = json.loads((tmp_path / "d.json").read_text("utf-8"))["chart"]["model"]["texts"][0]
    for value, name in ((24.0, "e.json"), (size["fontsize"], "back.json")):
        _ok(chartdoc.edit(tmp_path / "d.json", [_title(0, "fontsize", value)], tmp_path / name))
    _ok(chartdoc.reset(tmp_path / "e.json", "fig.texts_0", tmp_path / "reset.json"))
    for name in ("back.json", "reset.json"):
        _ok(chartdoc.render(tmp_path / name, tmp_path / "now.svg"))
        assert (tmp_path / "now.svg").read_bytes() == opened, name


@pytest.mark.parametrize(
    ("gid", "prop", "value"),
    [
        ("axes_0", "position", [0.15, 0.3, 0.6, 0.5]),
        ("axes_0.legend", "loc_anchor", [0.5, 0.5]),
    ],
)
def test_a_placement_by_the_user_stays_on_top_of_the_room_made(tmp_path, gid, prop, value):
    _ok(chartdoc.open_source(_script(tmp_path, _THREE), tmp_path / "d.json"))
    move = [dict(object=gid, prop=prop, value=value)]
    _ok(chartdoc.edit(tmp_path / "d.json", move, tmp_path / "moved.json"))
    moved = _previewed(tmp_path, tmp_path / "moved.json")
    bigger = [_title(0, "fontsize", 24.0)]
    _ok(chartdoc.edit(tmp_path / "moved.json", bigger, tmp_path / "both.json"))
    both = _previewed(tmp_path, tmp_path / "both.json")
    assert both == _previewed(tmp_path, tmp_path / "both.json") != moved
    _ok(chartdoc.reset(tmp_path / "both.json", "fig.texts_0", tmp_path / "undone.json"))
    assert _previewed(tmp_path, tmp_path / "undone.json") == moved


@pytest.mark.parametrize(
    "theme",
    [
        'legend.justification = "top"',
        'legend.justification = "bottom"',
        'legend.justification = "left"',
        'legend.justification.right = "right"',
        "legend.justification = c(0, 0.2)",
        'legend.justification.right = "top"',
        'legend.location = "plot", legend.justification = "top"',
    ],
)
def test_the_legend_follows_the_plot_by_its_own_alignment(tmp_path, theme):
    source = _script(tmp_path, _THREE + f" + theme({theme})")
    _ok(chartdoc.open_source(source, tmp_path / "d.json"))
    _preview_copy_and_reopened_agree(tmp_path, [(0, "fontsize", 24.0), (2, "text", "a\nb\nc")])


@pytest.mark.parametrize("value", ['"\\nT"', '"T\\n"', '"a\\n\\nb"'])
def test_a_script_with_blank_lines_in_a_title_opens(tmp_path, value):
    source = _script(tmp_path, f" + labs(title = {value})")
    _ok(chartdoc.open_source(source, tmp_path / "d.json"))


@pytest.mark.parametrize(
    "edits",
    [
        [(0, "fontsize", 20.0)],
        [(2, "text", "A caption that says much more than fits " * 4)],
        [(1, "text", "\n".join("abcdefgh")), (0, "text", "\n".join("abcdefg"))],
    ],
)
def test_the_edit_says_what_saving_would_say(tmp_path, edits):
    _ok(chartdoc.open_source(_script(tmp_path, _THREE), tmp_path / "d.json"))
    changes = [_title(*edit) for edit in edits]
    edited = _ok(chartdoc.edit(tmp_path / "d.json", changes, tmp_path / "e.json"))
    assert edited["copy"]["state"] == "pending"  # the edit does not wait for the copy
    said = chartdoc.copy_status(edited["copy"]["seq"], wait=120)
    saved = chartdoc.write_copy(tmp_path / "e.json", tmp_path / "copy.R")
    assert said["state"] == ("ok" if saved["ok"] else "refused")
    assert said["code"] == saved.get("code", "")
    assert [(r["writable"], r["reason"]) for r in said["records"]] == [
        (r["writable"], r["reason"]) for r in saved["records"]
    ]
    assert saved["ok"] == (tmp_path / "copy.R").exists()


@pytest.mark.parametrize(
    ("extra", "edit", "gone"),
    [
        ("", (0, "text", "A very long title " * 6), ["fig.texts_0"]),
        ("", (1, "text", "A very long subtitle " * 6), ["fig.texts_1"]),
        ("", (2, "text", "A very long caption " * 6), ["fig.texts_2"]),  # out on the left
        (
            " + theme(plot.title = element_text(hjust = 0.5))",
            (0, "text", "A very long centred title " * 4),
            ["fig.texts_0"],
        ),
        ("", (0, "text", "Short"), []),
        # already past the page when opened, and not made worse
        (
            ' + labs(title = paste(rep("A very long title", 6), collapse = " "))',
            (2, "text", "x"),
            [],
        ),
    ],
)
def test_a_text_that_an_edit_pushes_off_the_page_is_said(tmp_path, extra, edit, gone):
    _ok(chartdoc.open_source(_script(tmp_path, _THREE + extra), tmp_path / "d.json"))
    edited = _ok(chartdoc.edit(tmp_path / "d.json", [_title(*edit)], tmp_path / "e.json"))
    found = {n["code"]: n["params"]["objects"] for n in edited["notices"]}
    assert found == ({"chart_text_off_page": gone} if gone else {})
    # only said: the copy is still written
    assert chartdoc.copy_status(edited["copy"]["seq"], wait=120)["state"] == "ok"


@pytest.mark.parametrize(
    "box",
    [[-0.1, 0.5, 0.2, 0.1], [0.5, -0.1, 0.2, 0.1], [0.9, 0.5, 0.2, 0.1], [0.5, 0.95, 0.2, 0.1]],
)
def test_each_side_of_the_page_counts(box):
    result = {"manifest": {"elements": [{"gid": "fig.texts_0", "bbox": box}]}}
    assert chartdoc._off_page(result)["fig.texts_0"] > chartdoc._OFF_PAGE


def test_texts_that_leave_no_room_for_the_plot_are_refused_by_name(tmp_path):
    _ok(chartdoc.open_source(_script(tmp_path, _THREE), tmp_path / "d.json"))
    edit = [_title(0, "fontsize", 400.0)]
    refused = chartdoc.edit(tmp_path / "d.json", edit, tmp_path / "e.json")
    assert (refused["ok"], refused["code"]) == (False, "chart_page_bands_too_tall"), refused
    assert not (tmp_path / "e.json").exists()


@pytest.mark.parametrize(
    ("wrong", "code"),
    [
        # the copy shows another colour than the preview
        (lambda call: call.replace("#22AA44", "#AA2244"), "r_copy_differs"),
        # the copy no longer opens
        (lambda call: call + " + ggplot2::coord_polar()", "r_copy_not_reopenable"),
    ],
)
def test_a_copy_that_is_not_what_the_preview_shows_is_not_saved(tmp_path, monkeypatch, wrong, code):
    source = _script(tmp_path)
    chartdoc.open_source(source, tmp_path / "d.json")
    edit = [dict(object=_BAR, prop="facecolor", value="#22AA44")]
    _ok(chartdoc.edit(tmp_path / "d.json", edit, tmp_path / "e.json"))
    real = chartdoc._check_copy

    def spoiled(document, adapter, copied, home):
        lines = copied.read_text("utf-8").rstrip("\n").split("\n")
        if code == "r_copy_differs":
            lines = [wrong(line) for line in lines]
        else:
            lines[-1] = wrong("p <- p") + "\n" + lines[-1]
        copied.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return real(document, adapter, copied, home)

    monkeypatch.setattr(chartdoc, "_check_copy", spoiled)
    got = chartdoc.write_copy(tmp_path / "e.json", tmp_path / "copy.R")
    assert (got["ok"], got["code"]) == (False, code), _said(got)
    assert [(r["writable"], r["reason"]) for r in got["records"]] == [(False, code)]
    assert not (tmp_path / "copy.R").exists()


def test_object_names_show_a_dollar_without_its_backslash(tmp_path):
    source = _script(tmp_path)
    source.write_text(source.read_text("utf-8").replace('"ctrl"', '"cost $"'), encoding="utf-8")
    _ok(chartdoc.open_source(source, tmp_path / "d.json"))
    names = [o["series_name"] for o in chartdoc.objects(tmp_path / "d.json")]
    assert "cost $" in names and not any("\\" in name for name in names)


@pytest.mark.skipif(not svg_mutants.rasterizer(), reason="没有 rsvg-convert，无法判断看不看得出")
def test_the_picture_check_reports_every_change_one_can_see(tmp_path):
    """逐个改动画面上的图形，看得出的改动都要被存出前的画面核对报出来。

    “看得出”指平滑边缘与关掉抗锯齿（crispEdges）两种渲染下像素都有差别：只在一种渲染下出现的，
    是相邻色块之间的半像素接缝或取整误差，不算改动。
    """
    source = _script(
        tmp_path,
        ' + theme_bw() + labs(title = "A title", subtitle = "two\\nlines")'
        ' + scale_x_discrete(labels = c("a very long category name", "B", "C"))'
        " + theme(axis.text.x = element_text(angle = 45))",
    )
    source.write_text(
        source.read_text("utf-8").replace('"dodge")', '"dodge", colour = "black")'), "utf-8"
    )
    engine = chartdoc.engine_identity()
    _, found = chartdoc_r.draft(source)
    render = functools.partial(lambda d: chartdoc_r._render(tmp_path, chartdoc_r._parts(d, engine)))
    fitted = chartdoc_r.calibrate(found, render)
    drawn = render(fitted)
    assert chartdoc_r.verify(fitted, drawn) == []
    total, seen, missed = svg_mutants.missed(drawn, lambda svg: chartdoc_r.verify(fitted, svg))
    assert seen > 200 and missed == [], (total, seen, len(missed), missed[:20])


def test_a_legend_key_with_its_own_outline_is_drawn_and_follows_the_group(tmp_path):
    source = _script(
        tmp_path, ' + guides(fill = guide_legend(override.aes = list(colour = "black")))'
    )
    _ok(chartdoc.open_source(source, tmp_path / "d.json"))
    preview = _previewed(tmp_path, tmp_path / "d.json")
    assert chartdoc_r._compare(_redrawn(tmp_path, source), preview) == []
    edits = _outline(_SERIES, "#FF0000", 2)
    _ok(chartdoc.edit(tmp_path / "d.json", edits, tmp_path / "e.json"))
    _ok(chartdoc.write_copy(tmp_path / "e.json", tmp_path / "copy.R"))
    preview = _previewed(tmp_path, tmp_path / "e.json")
    assert chartdoc_r._compare(_redrawn(tmp_path, tmp_path / "copy.R"), preview) == []


@pytest.mark.parametrize(
    "extra",
    [
        # no field of the document says these: only the two drawings can tell
        "ggplot2::theme(legend.position = 'bottom')",
        "ggplot2::theme(panel.grid.major = ggplot2::element_line(colour = 'red'))",
    ],
)
def test_a_change_the_fields_do_not_name_is_not_saved(tmp_path, monkeypatch, extra):
    chartdoc.open_source(_script(tmp_path), tmp_path / "d.json")
    edit = [dict(object=_BAR, prop="facecolor", value="#22AA44")]
    _ok(chartdoc.edit(tmp_path / "d.json", edit, tmp_path / "e.json"))
    real = chartdoc._check_copy

    def spoiled(document, adapter, copied, home):
        lines = copied.read_text("utf-8").splitlines()
        at = max(i for i, line in enumerate(lines) if line.startswith("print("))
        lines.insert(at, f"p <- p + {extra}")
        copied.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return real(document, adapter, copied, home)

    monkeypatch.setattr(chartdoc, "_check_copy", spoiled)
    got = chartdoc.write_copy(tmp_path / "e.json", tmp_path / "copy.R")
    assert not got["ok"] and got["code"] in ("r_copy_differs", "r_copy_not_reopenable"), _said(got)
    assert not (tmp_path / "copy.R").exists()


@pytest.mark.parametrize(
    "theme",
    [
        "",
        ' + theme(legend.justification = "top")',
        ' + theme(legend.justification = "bottom")',
        " + theme(legend.justification = c(0, 0.2))",
    ],
)
def test_a_legend_taller_than_the_plot_is_written_and_opens_again(tmp_path, theme):
    _ok(chartdoc.open_source(_script(tmp_path, _THREE + theme), tmp_path / "d.json"))
    words = ["\n".join("abcdefgh"), "\n".join("abcdefg")]
    _preview_copy_and_reopened_agree(tmp_path, [(0, "text", words[0]), (1, "text", words[1])])


def test_only_the_last_of_quick_edits_is_checked(tmp_path):
    _ok(chartdoc.open_source(_script(tmp_path, _THREE), tmp_path / "d.json"))
    seqs = []
    for size in (19.0, 20.0, 21.0):
        edit = [_title(0, "fontsize", size)]
        edited = _ok(chartdoc.edit(tmp_path / "d.json", edit, tmp_path / "e.json"))
        seqs.append(edited["copy"]["seq"])
    assert seqs == sorted(set(seqs))
    said = [chartdoc.copy_status(seq, wait=120)["state"] for seq in seqs]
    assert said == ["superseded", "superseded", "ok"]
    undone = _ok(chartdoc.reset(tmp_path / "e.json", "fig.texts_0", tmp_path / "f.json"))
    assert chartdoc.copy_status(seqs[-1])["state"] == "superseded"
    assert chartdoc.copy_status(undone["copy"]["seq"], wait=120)["state"] == "ok"


def test_saving_has_the_last_word(tmp_path, monkeypatch):
    _ok(chartdoc.open_source(_script(tmp_path, _THREE), tmp_path / "d.json"))
    edit = [_title(0, "fontsize", 20.0)]
    edited = _ok(chartdoc.edit(tmp_path / "d.json", edit, tmp_path / "e.json"))
    assert chartdoc.copy_status(edited["copy"]["seq"], wait=120)["state"] == "ok"
    real = chartdoc_r._run

    def broken(script, work, home=""):
        if home:  # only the copy runs from somewhere else
            raise chartdoc_r.Refusal("r_script_failed", detail="gone")
        return real(script, work, home)

    monkeypatch.setattr(chartdoc_r, "_run", broken)
    saved = chartdoc.write_copy(tmp_path / "e.json", tmp_path / "copy.R")
    assert (saved["ok"], saved["code"]) == (False, "r_script_failed"), saved
    assert not (tmp_path / "copy.R").exists()


def test_a_reused_drawing_is_the_same_bytes_as_drawing_again(tmp_path, monkeypatch):
    _ok(chartdoc.open_source(_script(tmp_path, _THREE), tmp_path / "d.json"))
    document = chartdoc._read(tmp_path / "d.json")
    edits = [*document["source_overrides"], dict(gid="fig.texts_0", prop="fontsize", value=20.0)]
    asked = []
    real = pool.acquire_chart

    def counted(folder):
        worker = real(folder)
        request = worker.chart_request

        def draw(payload, timeout):
            asked.append(1)
            return request(payload, timeout)

        monkeypatch.setattr(worker, "chart_request", draw, raising=False)
        return worker

    monkeypatch.setattr(pool, "acquire_chart", counted)
    chartjob.drawings.clear()
    fresh = chartdoc._draw(document, edits)
    with chartjob.reusing():
        first = chartdoc._draw(document, edits)
        drawn = len(asked)
        again = chartdoc._draw(document, edits)
        assert len(asked) == drawn
        other = chartdoc._draw(document, document["source_overrides"])  # other input, other drawing
        assert len(asked) > drawn and other[0] != first[0]
    assert fresh[0] == first[0] == again[0]
    for key in ("manifest", "gid_roles", "svg_members", "facts"):
        assert fresh[1][key] == again[1][key], key


def _runs(monkeypatch) -> list:
    seen, real = [], chartdoc_r._run

    def counted(script, work, home=""):
        seen.append(home)
        return real(script, work, home)

    monkeypatch.setattr(chartdoc_r, "_run", counted)
    return seen


def test_r_is_not_run_again_for_the_same_inputs(tmp_path, monkeypatch):
    (tmp_path / "d.csv").write_text("cat,value\nA,1\nB,2\n", encoding="utf-8")
    source = tmp_path / "s.R"
    source.write_text(
        'library(ggplot2)\nd <- read.csv("d.csv")\n'
        "p <- ggplot(d, aes(cat, value)) + geom_col()\nprint(p)\n",
        encoding="utf-8",
    )
    runs = _runs(monkeypatch)
    with chartjob.reusing():
        first = chartdoc_r._facts(source)
        if Path(first["inputs"]["rhome"], "etc", "Rprofile.site").exists():
            # Debian and Ubuntu ship one: what it reads is unknown, so R runs every time
            assert chartdoc_r._facts(source) == first and len(runs) == 2
            return
        assert chartdoc_r._facts(source) == first and len(runs) == 1
        (tmp_path / "d.csv").write_text("cat,value\nA,1\nB,3\n", encoding="utf-8")
        assert chartdoc_r._facts(source)["bars"] != first["bars"] and len(runs) == 2
        monkeypatch.setenv("TAVOTTO_TEST_ANYTHING", "1")
        chartdoc_r._facts(source)
        assert len(runs) == 3
    chartdoc_r._facts(source)  # outside an edit, as when saving
    assert len(runs) == 4


@pytest.mark.parametrize(
    "line",
    [
        'title <- format(Sys.Date(), "%Y")',
        "n <- runif(1)",
        "f <- function(x) x",
        'name <- "d.csv"\nd <- read.csv(name)',
        "library(stats)",
        "readLines('s.R')",
    ],
)
def test_a_script_whose_inputs_are_not_clear_is_run_every_time(tmp_path, monkeypatch, line):
    (tmp_path / "d.csv").write_text("cat,value\nA,1\nB,2\n", encoding="utf-8")
    source = tmp_path / "s.R"
    source.write_text(
        f'library(ggplot2)\n{line}\nd <- data.frame(cat = c("A", "B"), value = c(1, 2))\n'
        "p <- ggplot(d, aes(cat, value)) + geom_col()\nprint(p)\n",
        encoding="utf-8",
    )
    runs = _runs(monkeypatch)
    with chartjob.reusing():
        chartdoc_r._facts(source)
        chartdoc_r._facts(source)
    assert len(runs) == 2


def test_two_documents_of_one_script_are_checked_apart(tmp_path):
    source = _script(tmp_path, _THREE)
    seqs = []
    for name in ("one", "two"):
        _ok(chartdoc.open_source(source, tmp_path / f"{name}.json"))
    for name in ("one", "two"):
        path, edit = tmp_path / f"{name}.json", [_title(0, "fontsize", 20.0)]
        seqs.append(_ok(chartdoc.edit(path, edit, path))["copy"]["seq"])
    assert [chartdoc.copy_status(s, wait=120)["state"] for s in seqs] == ["ok", "ok"]


@pytest.mark.parametrize("wrong", [False, True])
def test_saving_while_the_check_is_pending_still_judges_before_writing(
    tmp_path, monkeypatch, wrong
):
    _ok(chartdoc.open_source(_script(tmp_path, _THREE), tmp_path / "d.json"))
    go, judged, real = threading.Event(), [], chartdoc._check_copy
    behind = chartdoc._try_copy

    def held(document, records):
        go.wait(120)
        behind(document, records)

    def judge(document, adapter, copied, home):
        judged.append(copied)
        assert not (tmp_path / "copy.R").exists()  # nothing is in place before the judgement
        real(document, adapter, copied, home)
        if wrong:
            raise chartdoc.ChartDocError("differs", "r_copy_differs", fields=[])

    monkeypatch.setattr(chartdoc, "_try_copy", held)
    monkeypatch.setattr(chartdoc, "_check_copy", judge)
    edit = [_title(0, "fontsize", 20.0)]
    edited = _ok(chartdoc.edit(tmp_path / "d.json", edit, tmp_path / "e.json"))
    try:
        assert chartdoc.copy_status(edited["copy"]["seq"])["state"] == "pending"
        saved = chartdoc.write_copy(tmp_path / "e.json", tmp_path / "copy.R")
        assert len(judged) == 1
        assert saved["ok"] != wrong and (tmp_path / "copy.R").exists() != wrong, saved
    finally:
        go.set()
        chartdoc.copy_status(edited["copy"]["seq"], wait=120)
