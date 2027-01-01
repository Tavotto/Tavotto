"""MATLAB 存回：副本的文字、认对象的写法、几处共用一个属性，以及原图不被覆盖。

这里不启动 MATLAB；``run`` 是提取端 ``result.json`` 的样子。
"""

import json

import pytest

from tavotto.mchart import Refusal, writeback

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
        after[gid].update(values)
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
        (("fig.texts_0", "text", "x^2"), "matlab_formula_text"),
        (("fig.texts_0", "text", "a\nb"), "matlab_formula_text"),
        (("fig.texts_0", "fontsize", 0), "matlab_value_unsupported"),
        (("fig.texts_0", "weight", "light"), "matlab_value_unsupported"),
        (("axes_0", "xlim", [3, 1]), "matlab_value_unsupported"),
        (("axes_0.legend", "fontsize", 12), "matlab_save_unsupported"),
        (("axes_0.xticks", "major_step", 2), "matlab_save_unsupported"),
        (("axes_3.yticks", "fontsize", 9), "matlab_save_unsupported"),
    ],
)
def test_what_cannot_be_written_says_why(edit, reason):
    assert _plan({}, edit) == [{"reason": reason}]


def test_text_cannot_break_out_of_its_quotes():
    (made,) = _plan({}, ("fig.texts_0", "text", "it's'); delete(gcf); ('"))
    assert made["value"] == "'it''s''); delete(gcf); ('''"
    assert json.dumps(made)
