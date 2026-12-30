"""``model.math_layout``：图表自带的上下标与字体切换排法。"""

import pytest

from tavotto.engine import mixedtext

_TEXT = r"a$^{2}$ b$_{3}$ $\alpha\Omega$"


def _runs(**options):
    (row,) = mixedtext.math_runs(_TEXT, 0.7, 0.4, **options)
    return {run["text"]: run for run in row}


def test_defaults_lean_lowercase_greek_and_share_one_shift():
    runs = _runs()
    assert runs["2"] == {"text": "2", "scale": 0.7, "rise": 0.4}
    assert runs["3"]["rise"] == -0.4
    assert runs["α"]["style"] == "italic" and "style" not in runs["Ω"]


def test_options_change_only_what_they_name():
    runs = _runs(drop=0.15, upright_greek=True)
    assert (runs["2"]["rise"], runs["3"]["rise"]) == (0.4, -0.15)
    assert "style" not in runs["α"]


@pytest.mark.parametrize("text", ["plain", r"$\frac{1}{2}$", r"$x^{y^{2}}$", "$a$ and $"])
def test_text_it_cannot_lay_out_is_left_to_mathtext(text):
    assert mixedtext.math_runs(text, 0.7, 0.4) is None


def _ink(layout):
    """一张只有一个标题的图里，各段字的基线与字形。"""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    figure = Figure(figsize=(3, 1), dpi=72)
    canvas = FigureCanvasAgg(figure)
    text = figure.text(0.1, 0.4, _TEXT, fontsize=20)
    if layout:
        mixedtext.set_math_layout(figure, layout, 1.0)
    canvas.draw()
    return bytes(canvas.buffer_rgba()), text.get_window_extent(canvas.get_renderer()).bounds


def test_a_figure_without_the_layout_draws_as_before_after_it_is_installed():
    before = _ink(None)
    with_layout = _ink(dict(script_size=0.7, script_shift=0.4))
    assert with_layout != before
    assert _ink(None) == before
    for extra in (dict(subscript_shift=0.1), dict(upright_greek=True)):
        assert _ink(dict(script_size=0.7, script_shift=0.4, **extra))[0] != with_layout[0]


def test_only_a_recognised_symbol_borrows_a_bundled_face():
    (row,) = mixedtext.math_runs(r"y $\propto$ x", 0.7, 0.4)
    assert [run.get("borrow", False) for run in row if run["text"] == "∝"] == [True]


@pytest.mark.parametrize("text", [r"x$^{2}_{3}$", r"x$_{3}^{2}$"])
def test_a_subscript_beside_a_superscript_takes_its_own_drop(text):
    def rises(**options):
        (row,) = mixedtext.math_runs(text, 0.7, 0.4, **options)
        return {run["text"]: run["rise"] for run in row if "rise" in run}

    assert rises() == {"2": 0.4, "3": -0.4}
    assert rises(drop=0.2) == {"2": 0.4, "3": -0.2}
    assert rises(drop=0.2, paired_drop=0.3) == {"2": 0.4, "3": -0.3}
    (row,) = mixedtext.math_runs("x$_{3}$", 0.7, 0.4, drop=0.2, paired_drop=0.3)
    assert row[-1]["rise"] == -0.2


def test_a_real_minus_in_an_exponent_is_laid_out():
    (row,) = mixedtext.math_runs("m$^{−2}$ $\\mathrm{a−b}$", 0.7, 0.4)
    assert [run["text"] for run in row if run.get("borrow_missing")] == ["−2", "a−b"]


@pytest.mark.parametrize("lacks", [False, True])
def test_a_face_without_the_minus_borrows_a_bundled_one(lacks, monkeypatch):
    from matplotlib.text import Text

    monkeypatch.setattr(mixedtext, "_has_glyph", lambda prop, char: not lacks)
    prop = mixedtext._run_prop(Text(), {"text": "−2", "borrow_missing": True})
    assert (prop.get_file() is not None) is lacks
