"""MATLAB 存回：副本的文字、认对象的写法、几处共用一个属性，以及原图不被覆盖。

这里不启动 MATLAB；``run`` 是提取端 ``result.json`` 的样子。
"""

import json

import pytest

from tavotto.mchart import Refusal, texmarkup, writeback

_LOOKS = "matlab.graphics.chart.primitive.Line;0|"


def _run(*saves, script="plot.m", closed=False):
    return dict(
        script=f"/work/{script}",
        closed=closed,
        saves=[
            dict(
                name=name, line=line, file=file, figure=figure, looks=_LOOKS, script=f"/x/{script}"
            )
            for name, line, file, figure in saves
        ],
    )


_CHOSEN = dict(number=1, looks=_LOOKS)
_RECORD = dict(locators=[dict(target="ax(1)@2", name="LineWidth", value="3")])


def _copy(text, run, chosen=_CHOSEN, records=(_RECORD,), beside=None):
    data = text if isinstance(text, bytes) else text.encode()
    return writeback.copy_bytes(data, run, chosen, list(records), beside).decode("utf-8", "replace")


def test_every_save_on_a_line_goes_through_the_copy():
    text = "plot(1:3); saveas(gcf, 'a.png'); print('-dpdf', 'a');\n"
    made = _copy(text, _run(("saveas", 1, "/w/a.png", 1), ("print", 1, "/w/a", 1)))
    assert (
        "plot(1:3); tavotto_save('saveas', gcf, 'a.png'); tavotto_save('print', '-dpdf', 'a');"
        in made
    )
    assert "if any(count == [1 2])" in made
    assert "h = allchild(ax(1)); h = h(2);" in made and "set(h, 'LineWidth', 3);" in made


def test_only_the_chosen_figure_changes_when_a_loop_saves_several():
    text = "for k = 1:3\n  f = figure; plot(1:k); saveas(f, sprintf('%d.png', k));\nend\n"
    run = _run(*[("saveas", 2, f"/w/{k}.png", k) for k in (1, 2, 3)])
    made = _copy(text, run, dict(number=2, looks=_LOOKS))
    assert "if any(count == [2])" in made and made.count("tavotto_save('saveas'") == 1


def test_a_second_round_adds_to_the_same_section():
    text, run = "plot(1:3);\nsaveas(gcf, 'a.png');\n", _run(("saveas", 2, "/w/a.png", 1))
    once = _copy(text, run)
    line = next(i for i, v in enumerate(once.split("\n"), 1) if "tavotto_save('saveas'" in v)
    again = _copy(once, _run(("saveas", line, "/w/a.png", 1)))
    for only_once in ("function tavotto_save(", "function tavotto_edit(", "'tavotto_saves', 0"):
        assert again.count(only_once) == 1
    assert again.count("if any(count == [1])") == 2


def test_a_figure_that_is_never_saved_is_changed_before_the_local_functions():
    text = "%{\nfunction not_this\n%}\nplot(1:3);\nfunction helper\nend\n"
    made = _copy(text, _run())
    assert (
        made.index("plot(1:3);")
        < made.index("tavotto_edit(0, []);")
        < made.index("function helper")
    )
    assert "'Number', 1))" in made


def test_encoding_line_endings_and_words_outside_ascii_survive():
    text = "% 注释\r\nplot(1:3);\r\nsaveas(gcf, 'a.png');\r\n".encode("gbk")
    value = writeback._plain("时间")
    record = dict(locators=[dict(target="ax(1).XLabel", name="String", value=value)])
    run = _run(("saveas", 3, "/w/a.png", 1))
    made = writeback.copy_bytes(text, run, _CHOSEN, [record], None)
    assert "% 注释\r\n".encode("gbk") in made and made.count(b"\n") == made.count(b"\r\n")
    assert value == "char([26102 38388])" and value.encode() in made


def test_a_copy_kept_elsewhere_still_finds_the_data(tmp_path):
    run = _run(("saveas", 1, "/w/a.png", 1))
    assert _copy("saveas(gcf,'a.png');\n", run, beside="/data/it's").startswith(
        "addpath('/data/it''s');\n"
    )


@pytest.mark.parametrize(
    ("text", "run", "chosen", "code"),
    [
        ("print -dpng a\n", _run(("print", 1, "/w/a", 1)), {}, "matlab_save_call"),
        ("x = print('-dpng','a');\n", _run(("print", 1, "/w/a", 1)), {}, "matlab_save_call"),
        ("imwrite(x,'a.png');\n", _run(("imwrite", 1, "/w/a.png", 1)), {}, "matlab_save_call"),
        (
            "saveas(gcf,'p/a.png');\nsaveas(gcf,'q/a.png');\n",
            _run(("saveas", 1, "/w/p/a.png", 1), ("saveas", 2, "/w/q/a.png", 1)),
            {},
            "matlab_save_names",
        ),
        (
            "saveas(gcf,'a.png');\n",
            _run(("saveas", 1, "/w/a.png", 1)),
            {"looks": "more"},
            "matlab_figure_changed_later",
        ),
        ("plot(1)\n", _run(closed=True), {}, "matlab_figure_closed"),
        ("plot(1)\n", _run(), {"number": 0}, "matlab_figure_unnumbered"),
        ("function main\nplot(1)\nend\n", _run(), {}, "matlab_function_file"),
    ],
)
def test_scripts_it_cannot_copy_safely_are_refused(text, run, chosen, code):
    with pytest.raises(Refusal) as refused:
        _copy(text, run, _CHOSEN | chosen)
    assert refused.value.reason_code == code


def test_a_save_from_another_file_is_refused():
    run = _run(("saveas", 1, "/w/a.png", 1))
    run["saves"][0]["script"] = "/x/helper.m"
    with pytest.raises(Refusal):
        _copy("helper();\n", run)


@pytest.mark.parametrize(
    "after",
    [
        [("saveas", 1, "/c/plot2_figures/a.png", 1)],  # 漏了一次
        [("saveas", 1, "/c/plot2_figures/a.png", 1), ("print", 1, "/c/b", 1)],  # 会覆盖原图
        [("saveas", 1, "/c/plot2_figures/a.png", 1), ("print", 1, "/c/plot2_figures/x", 1)],
    ],
)
def test_a_copy_that_would_overwrite_the_original_images_is_refused(after):
    before = _run(("saveas", 1, "/w/a.png", 1), ("print", 1, "/w/b", 1))
    good = _run(("saveas", 1, "/c/plot2_figures/a.png", 1), ("print", 1, "/c/plot2_figures/b", 1))
    writeback.check_saves(before, good, "plot2.m")
    with pytest.raises(Refusal):
        writeback.check_saves(before, _run(*after), "plot2.m")


def _document():
    series = [
        dict(id="s1", kind="errorbar"),
        dict(id="s2", kind="line"),
        dict(id="s3", kind="line"),
    ]
    model = dict(
        axes=[dict(id="panel")], series=series, texts=[dict(id="t", data_anchor=dict(axes="panel"))]
    )
    owners = {"axes_0.e": "series:s1", "axes_0.l": "series:s2", "axes_0.m": "series:s3"}
    sources = dict(
        axes=[1],
        series=dict(
            s1=dict(type="ErrorBar", child=1, axes=1),
            s2=dict(type="ErrorBar", child=1, axes=1),
            s3=dict(type="Line", child=2, axes=1),
        ),
    )
    after = {
        "axes_0.e": dict(color="#111111", ecolor="#111111", linewidth=1),
        "axes_0.l": dict(color="#111111", linewidth=1, marker="None"),
        "axes_0.m": dict(
            color="#222222",
            linewidth=1,
            marker="o",
            markerfacecolor="none",
            markeredgecolor="#333333",
        ),
    }
    return dict(chart=dict(model=model)), owners, sources, after


def _plan(after_changes, *edits):
    document, owners, sources, after = _document()
    for gid, values in after_changes.items():
        after.setdefault(gid, {}).update(values)
    edits = [dict(gid=g, prop=p, value=v) for g, p, v in edits]
    return writeback.plan(edits, document, dict(owners=owners, after=after), sources)


def test_one_matlab_colour_shared_by_several_parts_needs_them_all_alike():
    edit = ("axes_0.l", "color", "#FF0000")
    (alone,) = _plan({"axes_0.l": dict(color="#ff0000")}, edit)
    assert alone == {"reason": "matlab_shared_property"}
    both = {"axes_0.l": dict(color="#ff0000"), "axes_0.e": dict(color="#FF0000", ecolor="#ff0000")}
    (together,) = _plan(both, edit)
    assert together == dict(target="ax(1)@1", name="Color", value="[1 0 0]")


def test_a_line_that_changes_colour_leaves_its_markers_as_shown():
    (made,) = _plan({"axes_0.m": dict(color="#ff0000")}, ("axes_0.m", "color", "#ff0000"))
    assert made["also"] == [("MarkerFaceColor", "'none'"), ("MarkerEdgeColor", "[0.2 0.2 0.2]")]
    # 记号的边宽也跟着 LineWidth 走，预览里不跟
    (width,) = _plan({"axes_0.m": dict(linewidth=3)}, ("axes_0.m", "linewidth", 3))
    assert width == {"reason": "matlab_shared_property"}


@pytest.mark.parametrize(
    ("edit", "reason"),
    [
        (("fig.texts_0", "text", "$x^2$"), "matlab_formula_text"),
        (("axes_0.m", "label", "x^2"), "matlab_formula_text"),
        (("fig.texts_0", "text", "a\nb"), "matlab_formula_text"),
        (("fig.texts_0", "fontsize", 0), "matlab_value_unsupported"),
        (("fig.texts_0", "weight", "light"), "matlab_value_unsupported"),
        (("axes_0", "xlim", [3, 1]), "matlab_value_unsupported"),
        (("axes_0.legend", "labelspacing", 1), "matlab_save_unsupported"),
        (("axes_0.xticks", "major_mode", "auto"), "matlab_save_unsupported"),
        (("axes_3.yticks", "fontsize", 9), "matlab_save_unsupported"),
    ],
)
def test_what_cannot_be_written_says_why(edit, reason):
    assert _plan({}, edit) == [{"reason": reason}]


def test_text_cannot_break_out_of_its_quotes():
    (made,) = _plan({}, ("fig.texts_0", "text", "it's'); delete(gcf); ('"))
    assert made["value"] == "'it''s''); delete(gcf); ('''"
    assert json.dumps(made)


@pytest.mark.parametrize(
    ("shown", "tex"),
    [
        (r"E$_{\mathrm{k}}$ = m$^{2}$", "E_{k} = m^{2}"),
        (r"$\mu$m", r"{\mu}m"),
        (r"rate $\alpha_{\mathrm{i}}$", r"rate {\alpha}_{i}"),
        (r"$\mathit{v}$ (s$^{-1}$)", r"{\it{v}} (s^{-1})"),
        (r"$x$", None),
        (r"$\mathit{x}^{n}$", r"{\it{x}}{\it^{n}}"),
        (r"20$^{\circ}$C", r"20^{\circ}C"),
        (r"\$5 and $10^{3}$", "$5 and 10^{3}"),
        (r"a_b $^{2}$", None),
        (r"$\frac{1}{2}$", None),
    ],
)
def test_formulas_become_the_markup_the_reader_knows(shown, tex):
    if tex is None:
        with pytest.raises(ValueError):
            texmarkup.markup(shown)
    else:
        assert texmarkup.markup(shown) == (tex, True)


def test_text_without_a_formula_is_written_letter_for_letter():
    (made,) = _plan({}, ("fig.texts_0", "text", r"a_b^c \d"))
    assert made["value"] == r"'a_b^c \d'"
    assert made["also"] == [("Interpreter", "'none'")]


def test_ticks_are_written_as_the_places_drawn_inside_the_axis():
    after = {
        "axes_0": dict(xlim=[5, 0]),
        "axes_0.xticks": dict(
            major_mode="step", major_step=2.5, major_values=[-2.5, 0, 2.5, 5, 7.5]
        ),
    }
    (made,) = _plan(after, ("axes_0.xticks", "major_step", 2.5))
    assert made == dict(target="ax(1).XAxis", name="TickValues", value="[0 2.5 5]")


def _with(extra_series, extra_sources, extra_owners, after):
    document, owners, sources, _ = _document()
    document["chart"]["model"]["series"] += extra_series
    sources["series"].update(extra_sources)
    return document, dict(owners=owners | extra_owners, after=after), sources


def test_one_bar_changes_colour_while_the_others_keep_theirs():
    document, view, sources = _with(
        [dict(id="b", kind="bar")],
        dict(b=dict(type="Bar", child=3, axes=1)),
        {"axes_0.barseries_0.bar_1": "series:b"},
        {"axes_0.barseries_0.bar_1": dict(facecolor="#ff0000")},
    )
    edits = [dict(gid="axes_0.barseries_0.bar_1", prop="facecolor", value="#ff0000")]
    (made,) = writeback.plan(edits, document, view, sources)
    lines = writeback._statements([dict(locators=[made])])
    assert lines[1] == "h = allchild(ax(1)); h = h(3);"
    assert lines[-1] == "h.CData(2, :) = [1 0 0];"
    assert any("repmat(h.FaceColor" in line for line in lines)


def test_a_marker_without_an_edge_does_not_gain_one():
    document, view, sources = _with(
        [dict(id="p", kind="line", style=dict(markeredgewidth=0))],
        dict(p=dict(type="Scatter", child=4, axes=1)),
        {"axes_0.p": "series:p"},
        {"axes_0.p": dict(marker="o", markeredgecolor="#ff0000", markersize=3)},
    )
    edits = [
        dict(gid="axes_0.p", prop="markeredgecolor", value="#ff0000"),
        dict(gid="axes_0.p", prop="markersize", value=3),
    ]
    edge, size = writeback.plan(edits, document, view, sources)
    assert edge["value"] == "'none'"
    assert (size["name"], size["value"]) == ("SizeData", "9")


def test_a_new_colour_range_keeps_the_small_ticks_inside_it():
    spec = dict(colorbar_minor_ticks=dict(values=[0.5, 2, 3, 20], length=1))
    model = dict(series=[dict(id="s1", image_spec=spec), dict(id="s2")])
    assert writeback._small_scale_ticks(model, "s1", [1, 10]) == [2, 3]
    assert writeback._small_scale_ticks(model, "s2", [1, 10]) == []
    record = dict(target="ax(1)", name="CLim", value="[1 10]", ticks="[1 10]", small_ticks="[2 3]")
    lines = writeback._statements([dict(locators=[record])])
    assert lines.index("ax(1).Colorbar.Ruler.MinorTickValues = [2 3];") < len(lines) - 1


def test_a_new_colour_range_keeps_the_ticks_of_its_colour_bar():
    document, view, sources = _with(
        [dict(id="h", kind="image", axes="panel", cbar_node="scale")],
        dict(h=dict(type="Image", child=1, axes=1)),
        {"axes_0.images_0": "series:h"},
        {
            "axes_0.images_0": dict(vmin=1, vmax=20),
            "axes_1.colorbar": dict(vmin=1, vmax=20),
            "axes_1.yticks": dict(major_values=[5, 10, 15, 20, 25]),
        },
    )
    edits = [
        dict(gid="axes_0.images_0", prop="vmax", value=20),
        dict(gid="axes_1.yticks", prop="fontsize", value=12),
        dict(gid="axes_1.title", prop="text", value="Depth"),
    ]
    limits, size, title = writeback.plan(edits, document, view, sources)
    assert limits == dict(target="ax(1)", name="CLim", value="[1 20]", ticks="[5 10 15 20]")
    assert (size["target"], size["name"]) == ("ax(1).Colorbar", "FontSize")
    assert title["target"] == "ax(1).Colorbar.Label"


def test_page_titles_are_found_by_the_kind_the_script_used():
    document, view, sources = _with([], {}, {}, {})
    document["chart"]["model"]["texts"].append(dict(id="all"))
    edit = dict(gid="fig.texts_1", prop="text", value="All")
    assert writeback.plan([edit], document, view, sources) == [
        {"reason": "matlab_save_unsupported"}
    ]
    (made,) = writeback.plan([edit], document, view, dict(sources, texts=dict(all="sgtitle")))
    lines = writeback._statements([dict(locators=[made])])
    assert lines[1] == "h = findall(fig, 'Type', 'subplottext');"


def test_words_inside_the_axes_are_written_to_the_object_that_holds_them():
    document, view, sources = _with([], {}, {}, {})
    anchor = dict(axes=document["chart"]["model"]["axes"][0]["id"], x=1, y=2)
    document["chart"]["model"]["texts"] += [
        dict(id="word", data_anchor=anchor),
        dict(id="line", data_anchor=anchor),
    ]
    sources = dict(
        sources,
        texts=dict(
            word=dict(child=3, type="Text", axes=1),
            line=dict(child=4, type="ConstantLine", axes=1),
        ),
    )
    edits = [
        dict(gid="fig.texts_1", prop="text", value="Peak"),
        dict(gid="fig.texts_2", prop="text", value="Limit"),
        dict(gid="fig.texts_2", prop="color", value="#ff0000"),
        dict(gid="fig.texts_2", prop="visible", value=False),
    ]
    *made, hidden = writeback.plan(edits, document, view, sources)
    assert [(m["target"], m["name"]) for m in made] == [
        ("ax(1)@3", "String"),
        ("ax(1)@4", "Label"),
        ("ax(1)@4", "LabelColor"),
    ]
    assert hidden["reason"] == "matlab_save_unsupported"


def test_a_subtitle_is_written_to_the_subtitle_and_not_the_title():
    document, view, sources = _with([], {}, {}, {})
    axes = document["chart"]["model"]["axes"][0]["id"]
    anchor = dict(axes=axes, x=0.5, y=1.0, space="axes")
    document["chart"]["model"]["texts"] += [
        dict(id="main", data_anchor=anchor),
        dict(id="below", data_anchor=anchor),
    ]
    edits = [dict(gid=f"fig.texts_{i}", prop="text", value="New") for i in (1, 2)]
    sources = dict(sources, texts=dict(below="Subtitle"))
    made = writeback.plan(edits, document, view, sources)
    assert [m["target"] for m in made] == ["ax(1).Title", "ax(1).Subtitle"]


def test_a_new_range_keeps_the_ticks_and_the_other_axis_of_the_preview():
    after = {
        "axes_0": dict(xlim=[-2, 2], ylim=[-2, 7]),
        "axes_0.xticks": dict(major_values=[-3, -2, 0, 2, 3]),
    }
    move = ("axes_0", "xlim", [-2, 2])
    (made,) = _plan(after, move)
    assert made["also"] == [("XTick", "[-2 0 2]"), ("YLim", "[-2 7]")]
    # 自己也改了的那一项照用户的写，不再替它写一遍。
    made, *_ = _plan(after, move, ("axes_0", "ylim", [0, 5]), ("axes_0.xticks", "major_step", 2))
    assert made["also"] == []
    document, view, sources = _with([], {}, {}, after | {"axes_0.yticks": dict(major_values=[0])})
    paired = dict(sources, sides=["right"])
    made, other = writeback.plan(
        [dict(gid="axes_0", prop=p, value=v) for p, v in (("xlim", [-2, 2]), ("ylim", [-2, 7]))],
        document,
        view,
        paired,
    )
    assert made["also"] == [("XTick", "[-2 0 2]")]
    assert other["also"] == [("TickValues", "[0]")]


def test_the_colour_range_goes_to_the_side_that_owns_the_points():
    """双纵轴两侧各有一份色阶范围：先切到那一侧，写完切回来。"""
    made = dict(target="ax(1)", name="CLim", value="[0 12]", side="left")
    assert writeback._statements([dict(locators=[made])])[1:] == [
        "side = ax(1).YAxisLocation;",
        "yyaxis(ax(1), 'left');",
        "set(ax(1), 'CLim', [0 12]);",
        "yyaxis(ax(1), side);",
    ]


def test_a_new_range_keeps_the_common_power_of_ten():
    document, view, sources = _with([], {}, {}, {"axes_0": dict(ylim=[0, 900])})
    axis = document["chart"]["model"]["axes"][0]
    axis.update(yscale="linear", fixed_ticks=dict(y={}), tick_divisors=dict(y=1e4))
    edits = [dict(gid="axes_0", prop="ylim", value=[0, 900])]
    made = writeback.plan(edits, document, view, sources)
    assert made[0]["also"] == [("YAxis.Exponent", 4)]
    assert writeback._statements([dict(locators=made)]) == [
        "ax = findall(fig, 'Type', 'axes');",
        "set(ax(1), 'YLim', [0 900]);",
        "ax(1).YAxis.Exponent = 4;",
    ]
    made = writeback.plan(edits, document, view, dict(sources, sides=["left"]))
    assert made[0]["also"] == [("Exponent", 4)]
    del axis["tick_divisors"]  # 原来没有倍数的也不让 MATLAB 添上
    assert writeback.plan(edits, document, view, sources)[0]["also"] == [("YAxis.Exponent", 0)]


def test_ranges_on_date_and_duration_axes_are_written_as_dates_and_durations():
    at = 19783 + 8 / 24  # 2024-03-01 08:00；画面上只记到小数后六位
    ticks = dict(major_values=[19783.25, round(at, 6)])
    shown = {"axes_0": dict(xlim=[19783.25, 19783.5], ylim=[0, 1]), "axes_0.xticks": ticks}
    document, view, sources = _with([], {}, {}, shown)
    major = [dict(value=v, label="") for v in (19783.25, at)]
    document["chart"]["model"]["axes"][0].update(
        xscale="linear", yscale="linear", fixed_ticks=dict(x=dict(major=major))
    )
    edits = [dict(gid="axes_0", prop="xlim", value=[19783.25, 19783.5])]
    date = "datetime(round({} * 86400, 3), 'ConvertFrom', 'posixtime')".format
    units = [dict(x=["date", "HH:mm"])]
    (made,) = writeback.plan(edits, document, view, dict(sources, units=units))
    assert made["value"] == date("[19783.25 19783.5]")
    assert made["also"] == [
        ("XTick", date("[19783.25 19783.3333333333]")),
        ("YLim", "[0 1]"),
        ("XAxis.TickLabelFormat", "'HH:mm'"),
    ]
    units = [dict(x=["duration", "m"])]
    (made,) = writeback.plan(edits, document, view, dict(sources, units=units))
    assert made["value"] == "seconds([19783.25 19783.5])"


def test_each_y_axis_is_written_to_its_own_ruler():
    document, view, sources = _with([], {}, {}, {})
    edits = [
        dict(gid="axes_0", prop="ylim", value=[0, 5]),
        dict(gid="axes_0.ylabel", prop="text", value="New"),
        dict(gid="axes_0", prop="xlim", value=[0, 9]),
    ]
    for side, number in (("left", 1), ("right", 2)):
        made = writeback.plan(edits, document, view, dict(sources, sides=[side]))
        ruler = f"ax(1).YAxis({number})"
        assert [(m["target"], m["name"]) for m in made] == [
            (ruler, "Limits"),
            (f"{ruler}.Label", "String"),
            ("ax(1)", "XLim"),
        ]
    records = [dict(locators=[dict(target="ax(1).YAxis(2)", name="FontSize", value="8")])]
    assert "ax(1).YAxis(2).Label.FontSize = size;" in writeback._statements(records)


def test_a_box_fill_is_saved_without_dragging_the_lines_that_follow_it():
    box = dict(axes="panel", x="x", y="y")
    series = [
        dict(box, id="s1", kind="region", quartile_box=dict(part="body")),
        dict(box, id="s2", kind="line", quartile_box=dict(part="median")),
        dict(box, id="s3", kind="region", quartile_box=dict(part="body")),
    ]
    document = dict(chart=dict(model=dict(series=series, axes=[dict(id="panel")], texts=[])))
    owners = {f"axes_0.{g}": f"series:{s}" for g, s in zip("abc", ("s1", "s2", "s3"))}
    looks = dict(edgecolor="#0000ff", linewidth=1)
    view = dict(
        owners=owners,
        after={
            "axes_0.a": dict(looks, facecolor="#ff0000"),
            "axes_0.b": dict(color="#00ff00", linewidth=1),
            "axes_0.c": dict(looks, facecolor="none"),
        },
    )
    source = dict(axes=1, child=1, type="BoxChart")
    sources = dict(axes=[1], series={s["id"]: source for s in series})
    edit = dict(gid="axes_0.a", prop="facecolor", value="#ff0000")
    (made,) = writeback.plan([edit], document, view, sources)
    assert made["name"] == "BoxFaceColor"
    assert [name for name, _ in made["also"]] == ["BoxEdgeColor", "BoxMedianLineColor"]
    edit = dict(gid="axes_0.c", prop="facecolor", value="#ff0000")  # 再画一遍的箱框没有填色
    assert writeback.plan([edit], document, view, sources) == [
        dict(reason="matlab_save_unsupported")
    ]
