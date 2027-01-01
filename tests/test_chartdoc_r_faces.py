"""Whole title and axis faces. Mixed runs within a label still need layout."""

import pytest

from tavotto import chartdoc, chartdoc_r
from tests.test_chartdoc_r import (
    _ok,
    _renderer as _renderer,
    _script,
    _title,
    pytestmark as pytestmark,
)
from tests.test_chartdoc_r_bars import _paint
from tests.test_chartdoc_r_lines import _edit, _plot
from tests.test_chartdoc_r_multilayer import _round_trip


def _check_faces(folder, expected):
    for name in ("a.svg", "b.svg", "c.svg"):
        drawing = chartdoc_r.display((folder / name).read_text("utf-8"))
        got = {m["text"]: m["face"] for m in drawing if m.get("text") in expected}
        assert got == expected


@pytest.mark.parametrize(
    "extra,expected",
    [
        (' + theme(axis.title = element_text(face = "bold"))', {"cat": "bold", "value": "bold"}),
        (' + theme(axis.title.x = element_text(face = "italic"))', {"cat": "italic", "value": ""}),
        (' + ggtitle("T") + theme(plot.title = element_text(face = "bold"))', {"T": "bold"}),
    ],
)
def test_previously_refused_title_faces_survive_bar_edits(tmp_path, extra, expected):
    _round_trip(_script(tmp_path, extra), [_paint()])
    _check_faces(tmp_path, expected)


def test_the_final_grobs_supply_faces_for_each_axis_and_each_title(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=c(1,2,3,1,2,3), y=c(3,-2,1,5,NA,6), g=rep(c("A","B"),each=3))
p <- ggplot(d,aes(x,y,colour=g)) + geom_point(na.rm=TRUE) +
  scale_x_continuous(breaks=1:3,name="Stage",sec.axis=dup_axis(name="Window")) +
  scale_y_continuous(name="Dose",sec.axis=sec_axis(~ . * 10,name="SI")) +
  labs(title="Main\\nSecond",subtitle="Context",caption="Lab board",colour="Arm") +
  theme_bw() + theme(plot.title=element_text(face="bold"),
                     plot.subtitle=element_text(face="italic"),
                     plot.caption=element_text(face="bold.italic"),
                     axis.title=element_text(face="italic"),
                     axis.text.x.bottom=element_text(face="bold",angle=40,hjust=1),
                     axis.text.y.left=element_text(face="bold.italic"),
                     axis.text.y.right=element_text(face="italic"),
                     legend.title=element_text(face="bold"))
""",
    )
    _round_trip(source, [_edit(1, "color", "#297BA9"), _title(0, "text", "Main\nNew row")])
    _check_faces(
        tmp_path,
        {
            "Stage": "italic",
            "Window": "italic",
            "Dose": "italic",
            "SI": "italic",
            "Context": "italic",
            "Lab board": "bolditalic",
            "Main": "bold",
            "Arm": "bold",
            "-2": "bolditalic",
            "-20": "italic",
        },
    )


def _missing_chinese_bold(source):
    from matplotlib.font_manager import FontProperties

    from tavotto.engine import chartmanifest
    from tavotto.engine.bridgeboot import load_render_modules

    _, draft = chartdoc_r.draft(source)
    runtime = load_render_modules()
    families = runtime.overrides._family_chain(draft["default_fontfamily"])
    prop = FontProperties(family=families, weight="bold")
    # The first face with the glyph wins, even if a later family has a bold file.
    # Older Matplotlib versions can see only the first face of a collection.
    for path, index, font in runtime.manifest._readable_faces(families, props=prop):
        if font.get_char_index(ord("甲")):
            bold, _ = chartmanifest.font_styles(path, index, font)
            return None if bold else font.family_name
    return families[0]


def test_western_and_chinese_glyphs_in_one_title_can_both_be_bold(tmp_path):
    source = _script(
        tmp_path, ' + labs(title="Dose 甲") + theme(plot.title=element_text(face="bold"))'
    )
    before = source.read_bytes()
    if family := _missing_chinese_bold(source):
        destination = tmp_path / "preview.json"
        result = chartdoc.open_source(source, destination)
        assert not result["ok"] and result["code"] == "r_font_face_unavailable"
        assert result["params"] == {"family": family, "face": "bold"}
        assert source.read_bytes() == before and not destination.exists()
        return
    _round_trip(source, [_paint()])
    _check_faces(tmp_path, {"Dose 甲": "bold"})


@pytest.mark.parametrize("face", ["italic", "bold.italic"])
def test_a_real_latin_italic_file_cannot_stand_in_for_missing_chinese_italics(tmp_path, face):
    source = _script(
        tmp_path, f' + labs(title="Dose 甲") + theme(plot.title=element_text(face="{face}"))'
    )
    before = source.read_bytes()
    destination = tmp_path / "preview.json"
    result = chartdoc.open_source(source, destination)
    assert not result["ok"] and result["code"] == "r_font_face_unavailable"
    assert result["params"]["face"] == face.replace(".", "")
    _check_missing_chinese_font(result["params"]["family"])
    assert source.read_bytes() == before and not destination.exists()


def _check_missing_chinese_font(family):
    from matplotlib.font_manager import FontProperties

    from tavotto.engine import chartmanifest
    from tavotto.engine.bridgeboot import load_render_modules

    runtime = load_render_modules()
    # Bundled fonts are added to a worker's font list on demand.
    runtime.overrides.cjk_fallback_tail()
    prop = FontProperties(family=[family], style="italic")
    path, index, font = next(runtime.manifest._readable_faces([family], props=prop))
    assert font.family_name == family
    assert font.get_char_index(ord("甲"))
    assert not chartmanifest.font_styles(path, index, font)[1]


def test_a_refused_italic_edit_leaves_the_same_document_editable(tmp_path):
    source = _script(tmp_path, ' + labs(title="Dose 甲")')
    doc = tmp_path / "plot.json"
    _ok(chartdoc.open_source(source, doc))
    original, before = source.read_bytes(), doc.read_bytes()
    result = chartdoc.edit(doc, [_title(0, "style", "italic")], doc)
    assert not result["ok"] and result["code"] == "r_font_face_unavailable"
    assert result["params"]["face"] == "italic"
    _check_missing_chinese_font(result["params"]["family"])
    assert doc.read_bytes() == before
    _ok(chartdoc.edit(doc, [_title(0, "color", "#0074A1")], doc))
    assert source.read_bytes() == original and doc.read_bytes() != before
    _ok(chartdoc.render(doc, tmp_path / "edited.svg"))
    assert "#0074a1" in (tmp_path / "edited.svg").read_text("utf-8").lower()


def test_a_single_axis_with_a_vector_of_faces_still_refuses(tmp_path):
    source = _script(tmp_path, ' + theme(axis.text.x=element_text(face=c("bold","italic","bold")))')
    before = source.read_bytes()
    destination = tmp_path / "preview.json"
    result = chartdoc.open_source(source, destination)
    assert not result["ok"] and result["code"] == "r_styled_ticks"
    assert source.read_bytes() == before and not destination.exists()


def test_a_bold_heading_does_not_authorize_a_matching_panel_label(tmp_path):
    source = _script(
        tmp_path,
        ' + geom_text(aes(label=cat),fontface="bold",show.legend=FALSE)'
        ' + ggtitle("A") + theme(plot.title=element_text(face="bold"))',
    )
    before = source.read_bytes()
    destination = tmp_path / "preview.json"
    result = chartdoc.open_source(source, destination)
    assert not result["ok"] and result["code"] == "r_styled_text"
    assert source.read_bytes() == before and not destination.exists()
