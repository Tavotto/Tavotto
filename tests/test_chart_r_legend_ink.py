"""Guide spans keep the samples, labels and data ink independently verifiable."""

from pathlib import Path
from xml.etree import ElementTree as ET

import matplotlib
import pytest
from matplotlib import font_manager

from tavotto import chartdoc, chartdoc_r
from tavotto.rchart import Refusal, legend, svg


@pytest.mark.parametrize("owner", ["axes_0.legend", "fig.legend_0"])
@pytest.mark.parametrize(
    "prop,field,value", [("title", "text", "Dose"), ("title_fontsize", "fontsize", 14)]
)
@pytest.mark.parametrize("last", ["title", "legend"])
def test_a_grid_heading_has_one_value_at_both_edit_addresses(owner, prop, field, value, last):
    original = "Group" if prop == "title" else 11
    change = dict(gid=owner, prop=prop, value=value)
    edits = [change, dict(gid=owner + ".title", prop=field, value=value)]
    if last == "legend":
        edits.reverse()
    edits[0] = dict(edits[0], value=original)
    saved = [edit.copy() for edit in edits]
    doc = dict(
        chart=dict(binding=dict(legend=[dict(grid_layout={})])),
        source_overrides=[dict(change, value=original)],
        overrides=edits,
    )
    assert chartdoc.effective_overrides(doc) == [change]
    assert chartdoc.effective_overrides(doc, user=False) == doc["source_overrides"]
    assert doc["overrides"] == saved
    # The superseded value no longer competes with the new one, but rendering
    # the old title or size still has to fail the actual readback.
    rendered = dict(gid=owner, editable=[dict(prop=prop, value=original)])
    manifest = dict(elements=[rendered])
    assert chartdoc._unapplied(chartdoc.effective_overrides(doc), dict(manifest=manifest)) == [
        f"{owner}.{prop}"
    ]


def test_a_cleared_grid_title_keeps_its_face_in_the_document_for_undo():
    original = dict(gid="axes_0.legend", prop="title", value="Dose")
    weight = dict(gid="axes_0.legend.title", prop="weight", value="bold")
    clear = dict(gid="axes_0.legend.title", prop="text", value="")
    doc = dict(
        chart=dict(binding=dict(legend=[dict(grid_layout={})])),
        source_overrides=[original, weight],
        overrides=[clear],
    )
    assert chartdoc.effective_overrides(doc) == [dict(original, value="")]
    assert doc["source_overrides"] == [original, weight]
    doc["overrides"] = []
    assert chartdoc.effective_overrides(doc) == [original, weight]


@pytest.mark.parametrize("source", [True, False], ids=["svglite", "preview"])
def test_clipped_data_point_right_of_the_legend_is_not_a_second_key(source):
    # coord_cartesian clips to x=220. The other data point is still on the
    # 360 pt sheet, even farther right than the matching sample at x=252.
    owner = "" if source else ' id="axes_0.legend"'
    drawing = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 360 180">
      <defs><clipPath id="panel"><rect width="220" height="180"/></clipPath></defs>
      <g id="data" clip-path="url(#panel)">
        <circle cx="52" cy="70" r="3" style="fill: #AA3355"/>
        <circle cx="310" cy="70" r="3" style="fill: #AA3355"/>
      </g>
      <g{owner}>
        <circle cx="252" cy="70" r="3" style="fill: #AA3355"/>
      </g>
    </svg>"""
    guides = [{"span": [3, 4]}] if source else [{"node": "legend"}]
    data, (key,) = legend.split(drawing, guides, source=source)
    slot = (0, 16, 16)
    assert svg.landmarks(key, -float("inf"), {slot})["keys"] == {slot: (244, 62, 260, 78)}
    panel = dict(x0=0, y0=0, x1=220, y1=180)
    gids = set() if source else {"data"}
    points = svg.primitives(data, float("inf"), panel, None, [svg.circle], gids, False)
    assert [p.points for p in points] == [(52, 70, 3), (310, 70, 3)]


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
