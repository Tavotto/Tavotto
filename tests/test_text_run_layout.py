"""逐段画的文字交给 matplotlib 的布局，结构和数值都要与它自己排的一致（各版本形状不同）。"""

import matplotlib
import pytest

matplotlib.use("agg")
import matplotlib.pyplot as plt

from tavotto.engine import mixedtext, originreplay

PIXEL = 1.0  # 3.11 按每行实际字形取高，逐段画按字体取高，差不到一个像素


def _flat(value):
    if isinstance(value, (tuple, list)):
        return [type(value).__name__, *(x for item in value for x in _flat(item))]
    return [value]


@pytest.mark.parametrize("va", ["baseline", "top", "center", "center_baseline"])
@pytest.mark.parametrize("ha", ["left", "right"])
@pytest.mark.parametrize("angle", [0, 30])
@pytest.mark.parametrize("mode", ["default", "anchor"])
def test_one_plain_style_lays_out_exactly_like_matplotlib(va, ha, angle, mode):
    fig = plt.figure()
    try:
        words = "first\nsecond line"
        text = fig.text(0.5, 0.5, words, va=va, ha=ha, rotation=angle, rotation_mode=mode)
        renderer = fig.canvas.get_renderer()
        box, rows, tail = text._get_layout(renderer)
        runs = [[{"text": row}] for row in words.split("\n")]
        mixedtext.set_runs(text, runs, plain=words, color="black", follow=True)
        drawn_box, drawn_rows, drawn_tail = text._get_layout(renderer)
        assert drawn_box.bounds == pytest.approx(box.bounds, abs=PIXEL)
        for ours, theirs in ((drawn_rows, rows), (drawn_tail, tail)):
            ours, theirs = _flat(ours), _flat(theirs)
            assert len(ours) == len(theirs)
            for a, b in zip(ours, theirs):
                assert a == (b if isinstance(b, str) else pytest.approx(b, abs=PIXEL))
        fig.canvas.draw()
    finally:
        plt.close(fig)


@pytest.mark.parametrize(
    ("notes", "by_line"),
    [
        ([], True),
        ([{"id": "note1", "line_step": 1.2}], True),
        ([{"id": "note1", "caption_parts": []}], True),
        ([{"id": "note1", "caption_parts": []}, {"id": "layer2_note1"}], False),
        ([{"id": "axis_title_x_top"}], False),
    ],
)
def test_only_plain_notes_tell_which_reader_drew_the_chart(notes, by_line):
    options = originreplay.annotation_options({"axes": [], "texts": notes})
    assert options["native_note_lines"] is by_line
