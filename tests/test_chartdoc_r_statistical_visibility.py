"""Visibility edits keep source rows, even for coincident rules and labels."""

import json
from xml.etree import ElementTree as ET

import pytest

from tavotto import chartdoc, chartdoc_r
from tavotto.rchart import Refusal, svg
from tests.test_chartdoc_r import _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_distributions import _continue
from tests.test_chartdoc_r_lines import _edit, _plot
from tests.test_chartdoc_r_multilayer import _round_trip

_POINTS = """
d <- data.frame(x=c(1,2,4,6,7), y=c(2,4,3,5,1))
p <- ggplot(d,aes(x,y)) + geom_point(colour="#9B6632") +
"""


def _words(path):
    return [node.text for node in ET.fromstring(path.read_bytes()).iter(svg._SVG + "text")]


def _fields(path):
    return chartdoc.values(json.loads(path.read_bytes()))


def test_hidden_reference_lines_keep_their_rows_and_ink_when_restored(tmp_path):
    source = _plot(
        tmp_path,
        _POINTS
        + """
geom_hline(yintercept=c(1,3,1,4),colour="#116767",linetype="dashed") +
geom_vline(xintercept=4) + geom_abline(slope=-.5,intercept=5)
""",
    )
    selected = (1, 3, 4, 5)
    edits = [_edit(i, "visible", False) for i in selected]
    edits.append(_edit(3, "color", "#698AC3"))
    _round_trip(
        source,
        edits,
        """
d <- ggplot_build(printed[[1]])$data
stopifnot(identical(d[[2]]$yintercept,c(1,3,1,4)), d[[2]]$colour[4L]=="#698AC3")
stopifnot(identical(d[[2]]$.tavotto_visible,c(FALSE,TRUE,FALSE,FALSE)))
stopifnot(!d[[3]]$.tavotto_visible,!d[[4]]$.tavotto_visible)
""",
    )
    copy = tmp_path / "c.json"
    fields = _fields(copy)
    for i in range(6):
        assert fields[f"axes_0.lines_{i}"]["visible"] == (i not in selected)
    _, again = _continue(copy, "restored", [_edit(i, "visible", True) for i in selected])
    fields = _fields(again)
    assert all(fields[f"axes_0.lines_{i}"]["visible"] for i in range(6))
    assert fields["axes_0.lines_3"]["color"].upper() == "#698AC3"


@pytest.mark.parametrize("flipped", [False, True])
def test_the_title_and_rotated_annotations_keep_their_distinct_slots(tmp_path, flipped):
    source = _plot(
        tmp_path,
        _POINTS
        + """
geom_hline(yintercept=1.5) + labs(title="Road") +
annotate("text", x=c(2,3,5), y=c(1.5,3,4), label=c("Mika","Road","Bass"),
         angle=c(-12,25,0), hjust=c(0,.5,1), colour="#186926")"""
        + (" + coord_flip()" if flipped else ""),
    )
    target = "fig.texts_2"
    _round_trip(
        source,
        [
            dict(object=target, prop="visible", value=False),
            dict(object=target, prop="rotation", value=-46),
            dict(object="fig.texts_1", prop="rotation", value=42),
            _edit(1, "visible", False),
        ],
        measure_labels=True,
    )
    assert _words(tmp_path / "a.svg").count("Road") == 2
    assert _words(tmp_path / "c.svg").count("Road") == 1
    fields = _fields(tmp_path / "c.json")
    assert not fields[target]["visible"]
    assert fields[target]["rotation"] == -46
    _, again = _continue(
        tmp_path / "c.json",
        "again",
        [dict(object=target, prop="visible", value=True)],
        measure_labels=True,
    )
    assert _words(again.with_suffix(".svg")).count("Road") == 2
    assert _fields(again)[target]["rotation"] == -46


def test_hidden_annotation_does_not_consume_the_first_legend_word(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=c(1,2,3,4), y=c(2,4,5,3), team=c("East","West","East","West"))
p <- ggplot(d, aes(x,y)) + geom_point(aes(colour=team), size=3) +
     annotate("text", x=c(1.4,3.8), y=c(3,4), label=c("Road","Road"), colour="#186926") +
     theme_void() + labs(title="Road")""",
    )
    target = "fig.texts_2"
    _round_trip(
        source,
        [dict(object=target, prop="visible", value=False)],
        "stopifnot(identical(ggplot_build(printed[[1]])$data[[2]]$.tavotto_visible,c(TRUE,FALSE)))",
        measure_labels=True,
    )
    copy = tmp_path / "c.json"
    assert not _fields(copy)[target]["visible"]
    assert _fields(copy)["fig.texts_1"]["visible"]
    words = _words(copy.with_suffix(".svg"))
    assert words.count("Road") == 2
    assert {"team", "East", "West"} <= set(words)
    _, restored = _continue(
        copy, "restored", [dict(object=target, prop="visible", value=True)], measure_labels=True
    )
    assert restored.with_suffix(".svg").read_bytes() == (tmp_path / "a.svg").read_bytes()


def _faces(path):
    drawn = chartdoc_r.display(path.read_text("utf-8"))
    return {m["text"]: m["face"] for m in drawn if m.get("text") in {"Mika", "Longer", "Bass"}}


def test_an_italic_annotation_keeps_its_face_beside_a_bold_title_and_after_hiding(tmp_path):
    source = _plot(
        tmp_path,
        _POINTS
        + """
labs(title="Road") + theme(plot.title=element_text(face="bold")) +
annotate("text", x=c(2,3,5), y=c(1.5,3,4), label=c("Mika","Road","Bass"),
         angle=c(-12,25,0), hjust=c(.17,.5,1), colour="#186926",
         fontface=c("bold","italic","bold.italic"))
""",
    )
    target = "fig.texts_2"
    _round_trip(
        source,
        [
            dict(object=target, prop="visible", value=False),
            dict(object=target, prop="rotation", value=-46),
            dict(object="fig.texts_1", prop="text", value="Longer"),
        ],
        measure_labels=True,
    )
    copy = tmp_path / "c.json"
    assert _faces(tmp_path / "a.svg") == {"Mika": "bold", "Bass": "bolditalic"}
    assert _faces(tmp_path / "c.svg") == {"Longer": "bold", "Bass": "bolditalic"}
    assert not _fields(copy)[target]["visible"]
    _, again = _continue(
        copy, "again", [dict(object=target, prop="visible", value=True)], measure_labels=True
    )
    for path, expected in [
        (tmp_path / "a.svg", ["bold", "italic"]),
        (tmp_path / "c.svg", ["bold"]),
        (again.with_suffix(".svg"), ["bold", "italic"]),
    ]:
        marks = chartdoc_r.display(path.read_text("utf-8"))
        assert sorted(m["face"] for m in marks if m.get("text") == "Road") == expected
    assert _fields(again)[target]["rotation"] == -46


def test_swapping_two_equal_words_faces_does_not_pass_the_row_check(tmp_path):
    script = _plot(
        tmp_path,
        _POINTS
        + """
annotate("text", x=c(2,5), y=c(1.5,4), label=c("One","One"),
         colour="#186926", fontface=c("italic","bold")) + coord_flip()
""",
    )
    facts, original = chartdoc_r._read(script, "", None)
    chartdoc_r.build(facts, original)
    root = ET.fromstring(original)
    a, b = [node for node in root.iter(svg._SVG + "text") if node.text == "One"]
    left, right = a.get("style"), b.get("style")
    assert left != right
    a.set("style", right)
    b.set("style", left)
    with pytest.raises(Refusal) as err:
        chartdoc_r.build(facts, ET.tostring(root, encoding="unicode"))
    assert err.value.reason_code == "r_styled_text"


def test_an_independent_annotation_cannot_authorize_a_matching_mapped_label(tmp_path):
    script = _plot(
        tmp_path,
        """
d <- data.frame(x=c(1,2),y=c(2,4))
p <- ggplot(d,aes(x,y)) + geom_col() +
    geom_text(aes(label=x),fontface="bold",show.legend=FALSE) +
    annotate("text", x=1.5,y=1,label="1",fontface="bold")
""",
    )
    before = script.read_bytes()
    output = tmp_path / "read.json"
    refused = chartdoc.open_source(script, output)
    assert not refused["ok"] and refused["code"] == "r_styled_text"
    assert not output.exists() and script.read_bytes() == before
