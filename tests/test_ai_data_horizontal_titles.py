"""横轴标题不能因左右留白不对称而被裁掉。量的是图上实际的字框。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_template as tpl
from tests.test_ai_data_layout_labels import _fig
from tests.test_ai_data_read_messy import runtime


def bounds(fig, ax):
    fig.draw_without_rendering()
    box = ax.xaxis.label.get_window_extent()
    return (
        box.x0 >= fig.bbox.x0
        and box.x1 <= fig.bbox.x1
        and box.y0 >= fig.bbox.y0
        and box.y1 <= fig.bbox.y1
    )


LONG = "Normalized movement of the forelimb during infusion compared with baseline (cm)"


@pytest.mark.parametrize(
    ("title", "unit"),
    [
        (LONG, "(cm)"),
        ("measured_average_distance_to_the_next_signal_maximum_in_the_recording (km)", "(km)"),
        (
            r"Total incident energy in the acquisition interval per square metre (J m$^{-2}$)",
            "(J m$^{-2}$)",
        ),
        ("T" * 64, ""),
    ],
)
@pytest.mark.parametrize("floor", [None, 8.0])
def test_a_horizontal_title_that_overflows_keeps_its_text_and_units(title, unit, floor):
    fig, ax = _fig(["1", "2", "3"], width=3.6, height=3, size=9)
    import matplotlib.pyplot as plt

    try:
        ax.set_ylabel("Response over the complete observation window after treatment (cm)")
        ax.set_xlabel(title)
        fig.tight_layout()
        assert not bounds(fig, ax)
        tpl.fit_fonts(fig, floor=floor)
        assert bounds(fig, ax)
        actual = ax.get_xlabel()
        assert "".join(actual.split()) == "".join(title.split())
        assert actual.endswith(unit)
        assert ax.xaxis.label.get_fontsize() >= (floor or 6)
        assert "\n" in actual
        assert ax.yaxis.label.get_window_extent().x0 >= 0
        assert ax.get_window_extent().height > fig.bbox.height * 0.45
        tpl.fit_fonts(fig, floor=floor)
        assert bounds(fig, ax) and ax.get_xlabel() == actual
    finally:
        plt.close(fig)


def test_a_short_title_is_untouched(tmp_path, monkeypatch):
    fig, ax = _fig(["1", "2", "3"])
    import matplotlib.pyplot as plt

    try:
        ax.set_xlabel("Time (s)")
        fig.tight_layout()
        before = (ax.get_xlabel(), ax.xaxis.label.get_fontsize(), ax.get_position().bounds)
        rt = runtime(tmp_path, monkeypatch)
        rt.fit_fonts(fig)
        assert (ax.get_xlabel(), ax.xaxis.label.get_fontsize(), ax.get_position().bounds) == before
        ax.set_xlabel(LONG)
        fig.tight_layout()
        rt.fit_fonts(fig)
        assert bounds(fig, ax)
        assert ax.get_xlabel().replace("\n", " ") == LONG
    finally:
        plt.close(fig)
