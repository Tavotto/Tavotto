"""Origin 2027 ends an inline run with its line: styled multiline labels repeat it per line."""

from pathlib import Path

import pytest

from support.origin_http import post_origin_copy, read_origin_copy
from tavotto.engine import originchart, origintext, originwrite
from tavotto.engine.opju import OriginFormatError
from test_chart_native_api import _render, project as _native_project
from test_origin_sunburst import _open

project = _native_project
PIE = Path(__file__).parent / "fixtures/origin/originlab/PieCat.opju"
SUNBURST = PIE.with_name("csunburst.opju")


@pytest.mark.parametrize(
    "style",
    [{"weight": "bold"}, {"style": "italic"}, {"color": "#FF0000", "weight": "bold"}],
    ids=["bold", "italic", "bold-red"],
)
def test_each_line_gets_its_own_run_and_reads_back(style):
    native = origintext.formatted("alpha (1)\r\n$(p,.1*)%\r\n\r\nbeta", style, (150,)).decode()
    for line in native.split("\r\n"):
        assert not line or (line.startswith("\\") and line.endswith(")"))
    label = origintext.parse(native)
    assert (label.text, label.style, label.percentages) == (
        "alpha (1)\r\n$(p,.1*)%\r\n\r\nbeta",
        style,
        (150,),
    )


@pytest.mark.parametrize("native", ["\\i(alpha\r\nbeta)", "\\b(\\i(alpha\nbeta))"])
def test_a_run_around_two_lines_is_not_read_as_styling_both(native):
    with pytest.raises(OriginFormatError):
        origintext.parse(native)
    assert origintext.inline_caption(native, 0) is None


def test_a_line_whose_parentheses_would_close_the_run_early_is_refused():
    with pytest.raises(OriginFormatError, match="Unbalanced"):
        origintext.formatted("1) first", {"style": "italic"}, ())
    assert origintext.formatted("1) first", {}, ()) == b"1) first"


@pytest.mark.parametrize(
    ("prop", "value", "run"), [("weight", "bold", "b"), ("style", "italic", "i")]
)
def test_a_two_line_sector_label_is_written_one_run_per_line(project, prop, value, run):
    client = project[0]
    response = client.post("/api/assets/import?name=pie.opju", data=PIE.read_bytes())
    assert response.status_code == 201, response.get_json()
    file, opened = response.get_json()["id"], response.get_json()["imported_chart"]
    gid = "axes_0.sector_label_12"
    patches = [e for e in opened["overrides"] if (e["gid"], e["prop"]) != (gid, prop)]
    patches.append({"gid": gid, "prop": prop, "value": value})
    hot = _render(client, opened["chart"], patches, file=file)
    saved = post_origin_copy(
        client, file, opened, chart=opened["chart"], patches=patches, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
    data = read_origin_copy(saved.get_json())
    assert f"\\{run}(%(c$))\r\n\\{run}($(p,.1*)%)".encode() in data
    again = client.post("/api/assets/import?name=pie2.opju", data=data).get_json()
    scene = _render(
        client,
        again["imported_chart"]["chart"],
        again["imported_chart"]["overrides"],
        file=again["id"],
    )
    element = next(e for e in scene["manifest"]["elements"] if e["gid"] == gid)
    assert next(f["value"] for f in element["editable"] if f["prop"] == prop) == value


def test_replacing_a_per_line_styled_caption_keeps_the_style():
    source = SUNBURST.read_bytes()
    (_, _, (layer,), stop), *_ = originchart.select_page(source, "Graph1")
    locations = {}
    notes = originchart._texts(source, layer, stop, locations, {})
    span = locations["PIE_1"][0]
    record = source[slice(*span)]
    before = notes["PIE_1"][0].encode()
    for after in (rb"\b(%(c$))" + b"\r\n" + rb"\b(two)", b"three\r\nfour"):
        record = originwrite._rewrite_text(record, {(0, len(before)): after})
        before = after
    assert rb"\b(three)" + b"\r\n" + rb"\b(four)" in record


@pytest.mark.parametrize("newline", ["", "\r\n\\f:Times New Roman(beta)"], ids=["one-line", "two"])
def test_new_wording_keeps_a_font_set_on_the_whole_caption(newline):
    source = SUNBURST.read_bytes()
    (_, _, (layer,), stop), *_ = originchart.select_page(source, "Graph1")
    locations = {}
    notes = originchart._texts(source, layer, stop, locations, {})
    record = source[slice(*locations["PIE_1"][0])]
    native = ("\\f:Times New Roman(alpha)" + newline).encode()
    record = originwrite._rewrite_text(record, {(0, len(notes["PIE_1"][0].encode())): native})
    words = b"new\r\nwords" if newline else b"new"
    record = originwrite._rewrite_text(record, {(0, len(native)): words})
    expected = b"\r\n".join(b"\\f:Times New Roman(" + w + b")" for w in words.split(b"\r\n"))
    assert expected in record


@pytest.mark.parametrize(
    ("page", "prop", "value"),
    [("Italic", "style", "italic"), ("Bold", "weight", "bold"), ("Color", "color", "#00ff00")],
)
def test_runs_that_origin_applied_to_both_lines_are_read_from_its_own_file(
    project, page, prop, value
):
    client = project[0]
    data = (PIE.parents[1] / "markup/multiline-markup.opju").read_bytes()
    opened = _open(client, data, "multiline.opju", page)
    notes = {}
    for element in _render(client, opened[1]["chart"], opened[1]["overrides"], file=opened[0])[
        "manifest"
    ]["elements"]:
        values = {f["prop"]: f["value"] for f in element.get("editable", [])}
        if "alpha" in str(values.get("text")):
            notes[values["text"].replace("\r", "")] = values[prop]
    # Origin drew the second line of the other label plain, with a stray parenthesis.
    assert notes.pop("alpha\nbeta") == value
    assert [(text.endswith("beta)"), styled != value) for text, styled in notes.items()] == [
        (True, True)
    ]


@pytest.mark.parametrize(
    "native",
    [
        b"\\b(alpha)\r\nbeta",
        b"\\i(alpha)\r\n\\c3(beta)",
        b"\\b(alpha)\r\n\\b(beta)",
        b"\\f:Times New Roman(alpha)\r\nbeta",
    ],
    ids=["one-bold-line", "two-formats", "shared", "one-font-line"],
)
def test_changing_one_line_leaves_the_other_lines_bytes(native):
    source = SUNBURST.read_bytes()
    (_, _, (layer,), stop), *_ = originchart.select_page(source, "Graph1")
    locations = {}
    notes = originchart._texts(source, layer, stop, locations, {})
    record = source[slice(*locations["PIE_1"][0])]
    record = originwrite._rewrite_text(record, {(0, len(notes["PIE_1"][0].encode())): native})
    first, second = native.split(b"\r\n")
    wanted = first + b"\r\n" + second.replace(b"beta", b"gamma")
    text = wanted.replace(b"\\b(", b"").replace(b"\\i(", b"").replace(b"\\c3(", b"")
    text = text.replace(b"\\f:Times New Roman(", b"")
    changed = originwrite._rewrite_text(record, {(0, len(native)): text.replace(b")", b"")})
    assert wanted + b"\x00" in changed


def test_unformatted_line_takes_a_literal_parenthesis():
    native = b"\\b(alpha)\r\nbeta"
    assert origintext.rewrapped(native.decode(), "alpha\r\n1) gamma") == b"\\b(alpha)\r\n1) gamma"
    with pytest.raises(origintext.OriginFormatError):
        origintext.rewrapped(native.decode(), "1) alpha\r\nbeta")


@pytest.mark.parametrize(
    "native",
    [b"alpha\r\nbeta", b"\\i(alpha)\r\n\\i(beta)", b"\\c3(alpha)\r\n\\c3(beta)"],
)
def test_bold_then_not_bold_returns_the_original_bytes(native):
    bold, size = origintext.edited(native, 20, {"weight": "bold"})
    assert bold != native
    assert origintext.edited(bold, size, {"weight": "normal"}) == (native, size)
