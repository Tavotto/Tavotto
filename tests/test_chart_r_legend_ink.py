"""A guide span permits only font faces the renderer and picture check understand."""

from pathlib import Path
from xml.etree import ElementTree as ET

import matplotlib
import pytest
from matplotlib import font_manager

from tavotto import chartdoc_r
from tavotto.rchart import Refusal, legend, svg


def test_grid_legend_keeps_the_requested_monospace_name_and_measures_an_equivalent_face(
    monkeypatch,
):
    from tavotto.engine import svgchart
    from tavotto.engine.bridgeboot import load_render_modules
    from tavotto.rendercore.svgfonts import FALLBACK_CHAINS

    # Exercise the alias path even on a machine with the real Courier face.
    alias = "Unavailable fixed pitch alias"
    installed = "DejaVu Sans Mono"
    monkeypatch.setitem(
        FALLBACK_CHAINS, "monospace", ("'Courier New'", alias, installed, "monospace")
    )
    runtime = load_render_modules().overrides
    before = runtime._family_chain(alias)
    available = runtime._family_chain(installed)
    with svgchart._svg_renderer(None, metric_compatible_fonts=True, grid_legends=True):
        assert runtime._family_chain(alias)[:2] == [alias, "Liberation Mono"]
        assert runtime._family_chain(installed) == available
        assert runtime._family_chain("monospace")[0] == "monospace"
    with svgchart._svg_renderer(None, metric_compatible_fonts=True):
        assert runtime._family_chain(alias) == before
    assert runtime._family_chain(alias) == before


@pytest.mark.parametrize(
    "ink,face",
    [
        ("font-style: italic", "italic"),
        ("font-weight: bold", "bold"),
        ("font-weight: 700; font-style: italic", "bolditalic"),
    ],
)
def test_only_legend_spans_admit_the_new_faces(ink, face):
    drawing = (
        '<svg xmlns="http://www.w3.org/2000/svg">'
        '<defs><clipPath id="a"><rect width="8" height="9"/></clipPath></defs>'
        f'<g><text x="1" y="2" style="{ink}">label</text></g></svg>'
    )
    assert svg._unread(drawing, legend_spans=[(1, 2)]) is None
    assert svg._text(ET.fromstring(drawing).find(".//{*}text"))["face"] == face
    for spans in [[], [(0, 1), (2, 5)]]:
        assert svg._unread(drawing, legend_spans=spans)[0] == "r_styled_text"
    assert svg._unread(drawing.replace(ink, "font-weight: 600"), legend_spans=[(1, 2)])
    mixed = drawing.replace("label", 'l<tspan style="font-weight: normal">abel</tspan>')
    assert svg._unread(mixed, legend_spans=[(1, 2)])[0] == "r_shape_unrecognised"


def test_the_font_notice_checks_the_selected_file_including_italic_and_weight(monkeypatch):
    fonts = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
    family = "DejaVu Sans"
    words = [dict(family=family, face=face) for face in ["", "bold", "italic", "bolditalic"]]
    assert not chartdoc_r._notices(words)
    # A family is installed, but only its roman face can be found.
    monkeypatch.setattr(font_manager, "findfont", lambda *a, **kw: str(fonts / "DejaVuSans.ttf"))
    assert not chartdoc_r._notices(words[:1])
    for selection in [words[1:], *([text] for text in words[1:])]:
        assert chartdoc_r._notices(selection) == [
            {"code": "r_font_unavailable", "params": {"family": family}}
        ]


def test_an_unsupported_guide_combination_has_an_r_refusal():
    # The model's validation remains authoritative, including after a geometry
    # has supplied additional samples for an existing key.
    entry = dict(index=0, series="s1", label="group", overlay=["s2"])
    guide = dict(id="main", node="legend", entries=[entry], rect=[0, 0, 30, 20])
    series = [dict(id=f"s{i}", axes="panel", kind="line") for i in (1, 2)]
    guides = [legend.Guide(guide, {}, [])]
    assert legend.bindings(guides, dict(id="panel"), dict(series=series)) == [guide]
    series[1]["kind"] = "bar"
    with pytest.raises(Refusal) as exc:
        legend.bindings(guides, dict(id="panel"), dict(series=series))
    assert exc.value.reason_code == "r_legend_unrecognised"
