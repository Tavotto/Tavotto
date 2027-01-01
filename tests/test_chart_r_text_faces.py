"""Verify the selected faces and the lifetime of the optional worker check."""

from pathlib import Path
from types import SimpleNamespace

import matplotlib
import pytest
from matplotlib.backends.backend_svg import RendererSVG
from matplotlib.font_manager import FontProperties
from matplotlib.ft2font import FT2Font

import tavotto
from tavotto import chartdoc_r, chartrender, svgscene
from tavotto.engine import chartmanifest, chartprocess, chartprofile, originchart, svgchart
from tavotto.rchart import Refusal
from tests.test_chart_native import setup_chart

_LATIN = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
_CJK = Path(tavotto.__file__).parent / "resources" / "fonts" / "noto"


@pytest.mark.parametrize(
    "face,western,eastern",
    [
        ("bold", "Bold", "Bold"),
        ("italic", "Oblique", "Regular"),
        ("bolditalic", "BoldOblique", "Bold"),
    ],
)
def test_every_font_that_supplies_a_glyph_must_have_the_face(face, western, eastern):
    west = _LATIN / f"DejaVuSans-{western}.ttf"
    east = _CJK / f"NotoSansSC-{eastern}.otf"
    fonts = [(str(path), 0, FT2Font(str(path))) for path in (west, east)]
    assert not fonts[0][2].get_char_index(ord("甲")) and fonts[1][2].get_char_index(ord("甲"))
    manifest = SimpleNamespace(_readable_faces=lambda *args: iter(fonts))
    prop = FontProperties(
        weight="bold" if "bold" in face else "normal",
        style="italic" if "italic" in face else "normal",
    )
    assert chartmanifest._missing_font_face("Dose", prop, manifest) is None
    missing = chartmanifest._missing_font_face("Dose 甲", prop, manifest)
    if face == "bold":
        assert missing is None
    else:
        assert missing == dict(family=fonts[1][2].family_name, face=face)


@pytest.mark.parametrize("weight", [600, 700])
def test_numeric_weights_alone_can_identify_a_real_bold_face(tmp_path, weight):
    from fontTools.ttLib import TTFont

    path = tmp_path / "numeric.ttf"
    with TTFont(_LATIN / "DejaVuSans-Bold.ttf") as table:
        table["OS/2"].usWeightClass = weight
        table["OS/2"].fsSelection &= ~(1 << 5)
        table["head"].macStyle &= ~1
        table.save(path)
    font = FT2Font(str(path))
    assert not getattr(font.style_flags, "value", font.style_flags) & 2
    manifest = SimpleNamespace(_readable_faces=lambda *args: [(str(path), 0, font)])
    prop = FontProperties(weight=weight)
    assert chartmanifest._missing_font_face("Dose", prop, manifest) is None
    regular = _LATIN / "DejaVuSans.ttf"
    roman = FT2Font(str(regular))
    manifest._readable_faces = lambda *args: [(str(regular), 0, roman)]
    assert chartmanifest._missing_font_face("Dose", prop, manifest) == dict(
        family=roman.family_name, face="bold"
    )


@pytest.mark.parametrize(
    "upright,slanted,available",
    [(900, True, True), (400, True, False), (700, True, False), (900, False, False)],
)
def test_italic_in_a_heavy_family_keeps_its_normal_weight(
    monkeypatch, tmp_path, upright, slanted, available
):
    from fontTools.ttLib import TTFont
    from matplotlib import font_manager

    def save_face(name, weight):
        path = tmp_path / name
        with TTFont(_LATIN / name) as table:
            table["OS/2"].usWeightClass = weight
            table.save(path)
        return str(path)

    regular = save_face("DejaVuSans.ttf", upright)
    selected = save_face("DejaVuSans-BoldOblique.ttf", 900) if slanted else regular
    drawn = FT2Font(selected)

    def resolve(prop, *, fallback_to_default):
        assert not fallback_to_default and prop.get_family() == [drawn.family_name]
        assert prop.get_weight() == "normal"
        return regular if prop.get_style() == "normal" else selected

    monkeypatch.setattr(font_manager, "findfont", resolve)
    # The second family supplies the glyph. Its ordinary face is the reference.
    prop = FontProperties(family=["First", drawn.family_name], style="italic")
    manifest = SimpleNamespace(_readable_faces=lambda *args: [(selected, 0, drawn)])
    problem = chartmanifest._missing_font_face("Dose", prop, manifest)
    notices = chartdoc_r._notices([dict(family=drawn.family_name, face="italic")])
    assert prop.get_family()[0] == "First" and prop.get_style() == "italic"
    if available:
        assert problem is None and not notices
    else:
        assert problem == dict(family=drawn.family_name, face="italic")
        assert notices == [dict(code="r_font_unavailable", params=dict(family=drawn.family_name))]


@pytest.mark.parametrize("ordinary_slant", [False, True])
def test_bold_alone_cannot_introduce_an_extra_slant(monkeypatch, ordinary_slant):
    from matplotlib import font_manager

    regular = _LATIN / ("DejaVuSans-Oblique.ttf" if ordinary_slant else "DejaVuSans.ttf")
    selected = str(_LATIN / "DejaVuSans-BoldOblique.ttf")
    drawn = FT2Font(selected)

    def resolve(prop, *, fallback_to_default):
        assert not fallback_to_default and prop.get_family() == [drawn.family_name]
        assert prop.get_style() == "normal" and prop.get_file() is None
        return selected if prop.get_weight() == "bold" else str(regular)

    monkeypatch.setattr(font_manager, "findfont", resolve)
    prop = FontProperties(fname=selected, weight="bold")
    manifest = SimpleNamespace(_readable_faces=lambda *args: [(selected, 0, drawn)])
    problem = chartmanifest._missing_font_face("Dose", prop, manifest)
    notices = chartdoc_r._notices([dict(family=drawn.family_name, face="bold")])
    assert prop.get_file() == selected and prop.get_weight() == "bold"
    if ordinary_slant:
        assert problem is None and not notices
    else:
        assert problem == dict(family=drawn.family_name, face="bold")
        assert notices == [dict(code="r_font_unavailable", params=dict(family=drawn.family_name))]


def test_a_variable_font_only_counts_at_the_selected_weight_and_slant(tmp_path):
    from fontTools.ttLib import TTFont, newTable
    from fontTools.ttLib.tables._f_v_a_r import Axis, NamedInstance

    path = tmp_path / "variable.ttf"
    with TTFont(_LATIN / "DejaVuSans.ttf") as font:
        variations = font["fvar"] = newTable("fvar")
        for tag, lo, default, hi in [("wght", 100, 400, 900), ("slnt", -12, 0, 0)]:
            axis = Axis()
            axis.axisTag, axis.axisNameID = tag, 256
            axis.minValue, axis.defaultValue, axis.maxValue = lo, default, hi
            variations.axes.append(axis)
        for weight, angle in [(600, 0), (700, -12)]:
            instance = NamedInstance()
            instance.subfamilyNameID = 257
            instance.coordinates = dict(wght=weight, slnt=angle)
            variations.instances.append(instance)
        font.save(path)
    face = SimpleNamespace(style_flags=0, face_flags=1 << 8, get_sfnt_table=lambda name: {})
    assert chartmanifest.font_styles(path, 0, face) == (False, False)
    assert chartmanifest.font_styles(path, 1 << 16, face) == (True, False)
    assert chartmanifest.font_styles(path, 2 << 16, face) == (True, True)


def test_plain_text_does_not_even_look_up_faces():
    assert chartmanifest._missing_font_face("Plain 甲", FontProperties(), None) is None


def test_a_failed_draw_restores_the_previous_renderer():
    draw = RendererSVG.draw_text
    with pytest.raises(ValueError, match="draw failed"), chartmanifest._check_drawn_faces(None):
        assert RendererSVG.draw_text is not draw
        raise ValueError("draw failed")
    assert RendererSVG.draw_text is draw


@pytest.mark.parametrize("origin", [True, False], ids=["Origin", "Python"])
def test_face_checks_do_not_leak_into_other_drawings_in_the_same_worker(monkeypatch, origin):
    _, model, _, frame = setup_chart()
    model["axes"][0]["xlabel"] = "Dose"
    options = dict(render_profile=chartprofile.NATIVE_PROFILE)
    if origin:
        path = Path(__file__).parent / "fixtures" / "origin" / "iris.opju"
        scene, chart, edits, _ = originchart.import_page(
            path.read_bytes(), model["engine"], fields={}, layout={}
        )
        model = chart["model"]
        frame = chartrender.source_frame(scene, svgscene.scene_inventory(scene))
        options.update(patches=edits, legend=chart["binding"].get("legend", []))
        assert model["metric_compatible_fonts"] is True

    requests = []

    def draw(root, request, *, timeout):
        requests.append(request)
        return {"ok": True, **svgchart.execute_request(request)}

    monkeypatch.setattr(chartprocess, "run_request", draw)
    before = chartrender.scaffold(None, model, frame, **options)
    assert "check_font_faces" not in requests[0] and "missing_font_face" not in before["facts"]
    # Force the checked drawing to report a missing style in this same worker.
    with monkeypatch.context() as patch:
        patch.setattr(
            chartmanifest,
            "_missing_font_face",
            lambda *args: dict(family="Family", face="italic"),
        )
        with pytest.raises(Refusal) as refusal:
            chartdoc_r.scaffold(None, model, frame, **options)
        assert refusal.value.reason_code == "r_font_face_unavailable"
        assert requests[1]["check_font_faces"] is True
    monkeypatch.setattr(chartmanifest, "_check_drawn_faces", lambda m: pytest.fail("leaked"))
    again = chartrender.scaffold(None, model, frame, **options)
    assert requests[0] == requests[2]
    assert before == again
