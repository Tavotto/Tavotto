"""Origin 2027 (10.4) image keys: how a name is laid out in the saved legend box.

Every row is one page of a reopened export (the rules, wrap, wrap2 and wrap3 samples,
and two write-back files): the saved box width in page points, and what Origin drew.
"""

from pathlib import Path

import pytest

from tavotto.engine import originlegend
from test_chart_native_api import project as _native_project

project = _native_project
# Pages of these are refused, so the every-page-opens test skips this folder.
FIXTURES = Path(__file__).parent / "fixtures/origin/refused"

AUTO, TYPED = True, False  # the matrix's own name (%(1)) or a typed caption
BESIDE, UNDER = False, True
PAGES = [
    # rules: typed captions in boxes Origin sized to them.
    *[
        (TYPED, name, 14, width, BESIDE, [name])
        for name, width in [
            ("a", 42.48),
            ("Hi", 49.56),
            ("Height", 77.88),
            ("ABCDEFGHIJ", 106.2),
            ("ABCDEFGHIJKLMNO", 141.6),
            ("ABCDEFGHIJKLMNOPQRST", 177.0),
            ("aaaa bbbb", 99.12),
            ("高", 49.44),
            ("高度分布", 91.56),
            ("高度分布图表示意", 147.72),
            ("a 高度分布图表示意", 161.88),
        ]
    ],
    # A typed caption's second line starts at the strip's left edge.
    (TYPED, "a b c d e f g h i j k l", 14, 184.08, BESIDE, ["a b c d e f g h i j k", "l"]),
    # wrap: the matrix's name in a new graph's box.
    (AUTO, "Temperature of the sample surface", 14, 108.24, UNDER,
     ["Temperature of", "the sample", "surface"]),
    (AUTO, "Sample temperature", 14, 108.24, UNDER, ["Sample", "temperature"]),
    (AUTO, "Normalized photoluminescence intensity of the annealed film at room temperature",
     14, 108.24, UNDER,
     ["Normalized", "photoluminescence", "intensity of", "the annealed", "film at room",
      "temperature"]),
    # Every character fits the column beside the strip: a hanging indent.
    (AUTO, "样品表面温度随时间的变化情况记录", 14, 108.24, BESIDE,
     ["样品表面温", "度随时间的", "变化情况记", "录"]),
    (AUTO, "样品 A 的表面温度 (K) surface", 14, 108.24, BESIDE,
     ["样品 A 的", "表面温度", "(K)", "surface"]),
    # wrap2
    (AUTO, "Temperature of the sample surface", 28, 322.92, BESIDE,
     ["Temperature of the", "sample surface"]),
    (AUTO, "Temperature of the sample surface", 10, 116.16, BESIDE,
     ["Temperature of the", "sample surface"]),
    (AUTO, "Signal-to-noise ratio of photo-diode", 14, 108.24, UNDER,
     ["Signal-to-noise", "ratio of", "photo-diode"]),
    (AUTO, "Electroencephalographically measured value", 14, 108.24, UNDER,
     ["Electroencephalographically", "measured value"]),
    # wrap3: nothing to break, so one line under the strip.
    *[
        (AUTO, name, 14, 108.24, UNDER, [name])
        for name in [
            "Electroencephalographically",
            "Electroencephalographically_measured_value",
            "Signal-to-noise-ratio-of-the-photodiode",
            "Intensity/counts/second/square/metre",
            "Temperature(K),sample.surface:front;side",
        ]
    ],
    # Short names and the matrix's own range (Q2, Q3, units samples).
    (AUTO, "Intensity", 14, 108.24, BESIDE, ["Intensity"]),
    (AUTO, "[tvm]MSheet1!1", 14, 108.24, UNDER, ["[tvm]MSheet1!1"]),
    (AUTO, "[tvm]MSheet1!1", 14, 134.52, BESIDE, ["[tvm]MSheet1!1"]),
    # A write-back leaves a narrow box: the typed name drops under the strip.
    (TYPED, "Height", 14, 46.32, UNDER, ["Height"]),
]  # fmt: skip


@pytest.mark.parametrize(("auto", "name", "size", "width", "under", "lines"), PAGES)
def test_the_layout_origin_drew(auto, name, size, width, under, lines):
    assert originlegend.key_layout(name, size, width, auto=auto) == (under, lines)


def test_a_character_of_unknown_width_is_only_refused_when_it_decides():
    assert originlegend.key_layout("μ", 14, 108.24, auto=True) == (False, ["μ"])
    assert originlegend.key_layout("μμμμμμμ", 14, 108.24, auto=True) is None


@pytest.mark.parametrize("auto", [True, False])
def test_a_name_the_two_default_fonts_place_differently_is_refused(auto):
    """Capitals fit beside the strip in SimSun but not in Arial."""
    assert originlegend.key_layout("TEMPERATUR", 14, 108.24, auto=auto)[0] is False
    assert originlegend.key_position("TEMPERATUR", 14, 108.24, auto=auto) is None
    assert originlegend.key_position("Intensity", 14, 108.24, auto=auto) is False


def test_a_box_fitted_to_the_name_in_simsun_settles_the_font():
    assert originlegend.key_position("ABCDEFGHIJ", 14, 106.2, auto=False) is False


def _open(client, path, page):
    return client.post(f"/api/assets/import?name={page}.opju&page={page}", data=path.read_bytes())


@pytest.mark.parametrize("page", [f"N{i:02d}" for i in range(12)])
def test_typed_captions_open_or_are_refused(project, page):
    response = _open(project[0], FIXTURES / "key-names.opju", page)
    if page == "N06":  # two lines: not drawn yet
        assert response.status_code != 201
        return
    assert response.status_code == 201, response.get_json()
    stacked = '"column_layout": "stacked"' in str(response.get_json()).replace("'", '"')
    assert stacked == (page == "N05")


@pytest.mark.parametrize("page", ["Default", "TwoWords", "LongOne", "Chinese", "Mixed"])
def test_names_written_on_several_lines_are_refused(project, page):
    assert _open(project[0], FIXTURES / "key-wraps.opju", page).status_code != 201


_STACKED = '"column_layout": "stacked"'


def _placement(client, path, page):
    response = _open(client, path, page)
    assert response.status_code == 201, response.get_json()
    return str(response.get_json()).replace("'", '"')


def test_a_name_the_page_edge_would_cut_goes_under_the_strip(project):
    """Origin, drawing N05 in Arial, writes it under the strip; N04 still fits."""
    path = FIXTURES / "key-names.opju"
    assert _STACKED in _placement(project[0], path, "N05")
    assert _STACKED not in _placement(project[0], path, "N04")


def test_only_a_line_that_leaves_the_page_is_moved():
    name = "ABCDEFGHIJKLMNOPQRST"
    assert originlegend.key_overflows(name, 14, 177.0, 215.0, auto=False)
    assert not originlegend.key_overflows(name, 14, 177.0, 260.0, auto=False)
    # A box that holds the Arial line keeps it beside the strip, as Origin does.
    assert not originlegend.key_overflows(name, 14, 260.0, 215.0, auto=False)
